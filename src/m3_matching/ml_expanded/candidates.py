"""Extract only requested publications and isolate ambiguous candidate identities."""

from collections import Counter, defaultdict
import json
import mmap
import re

from rapidfuzz.distance import Levenshtein

from src.common.ids import normalize_arxiv_id
from src.m3_matching.cleaning import normalize_doi, prepare_reference_record
from src.m3_matching.ml_original.source_qa import require

S2_ID = re.compile(r"[0-9a-f]{40}", re.I)
DOI = re.compile(r"10\.\d{4,9}/\S+", re.I)


def publication_rows(path, publication_ids):
    """Seek by the first field of top-level records in the frozen JSON exports."""
    ids = b"|".join(re.escape(pid.encode("ascii")) for pid in sorted(publication_ids))
    marker = re.compile(rb'(?m)^  \{\r?\n    "arxiv_id": "(' + ids + rb')"')
    result = defaultdict(list)
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        require(data[:23].replace(b"\r", b"").startswith(b'[\n  {\n    "arxiv_id":'),
                f"Unexpected JSON record layout: {path.name}")
        for match in marker.finditer(data):
            end = data.find(b"\n  }", match.end())
            require(end != -1, f"Unclosed JSON record in {path.name}")
            row = json.loads(data[match.start():end + 4])
            pid = match[1].decode("ascii")
            require(row["arxiv_id"] == pid, "Publication seek returned an unrelated row")
            result[pid].append(row)
    require(set(result) == set(publication_ids), f"Missing requested publication in {path.name}")
    return result


def s2_id(row):
    value = row.get("ref_s2_id")
    return value.lower() if isinstance(value, str) and S2_ID.fullmatch(value) else None


def dois(row):
    external = row.get("external_ids") or row.get("externalIds") or {}
    found = [row.get("ref_doi"), row.get("doi"), row.get("DOI")]
    if isinstance(external, dict):
        found.extend(value for key, value in external.items() if key.lower() == "doi")
    normalized = {normalize_doi(value) for value in found if isinstance(value, str)}
    return {value for value in normalized if value and DOI.fullmatch(value)}


def canonical_arxiv(value):
    if isinstance(value, str):
        try:
            return normalize_arxiv_id(value)
        except ValueError:
            pass
    return None


def arxiv_claim(row):
    external = row.get("external_ids") or row.get("externalIds") or {}
    return bool(row.get("ref_arxiv_id") or
                (isinstance(external, dict) and any(key.lower() == "arxiv" and val for key, val in external.items())) or
                any(value.startswith("10.48550/arxiv.") for value in dois(row)))


def clean_candidate(row, doi=None):
    # In the raw table arxiv_id names the citing publication.
    fields = {key: val for key, val in row.items()
              if key not in ("arxiv_id", "doi", "ref_doi", "DOI", "external_ids", "externalIds")}
    return prepare_reference_record({**fields, "ref_doi": doi})


def identity_signature(record):
    return record["title_norm"], tuple(record["authors_norm"]), record["year_norm"], record["doi_norm"]


def near_title(first, second, threshold, minimum):
    a, b = first["title_norm"], second["title_norm"]
    if min(len(a), len(b)) < minimum:
        return False
    a_authors, b_authors = first["authors_norm"], second["authors_norm"]
    year = first["year_norm"]
    return bool(year is not None and year == second["year_norm"] and a_authors and b_authors
                and a_authors[0] == b_authors[0] and Levenshtein.normalized_similarity(a, b) >= threshold)


def expanded_pool(pid, arxiv_rows, raw_rows, frozen_ids, policy):
    require(all(row["arxiv_id"] == pid for row in (*arxiv_rows, *raw_rows)),
            "Reference belongs to a different citing publication")
    observed = {canonical_arxiv(row.get("ref_arxiv_id")) for row in arxiv_rows}
    require(observed == set(frozen_ids), "Authoritative arXiv reference identities differ from frozen P1")
    official_s2 = {s2 for row in arxiv_rows if (s2 := s2_id(row))}
    arxiv_like_s2 = set(official_s2)
    arxiv_dois = set()
    arxiv_metadata = [clean_candidate(row) for row in arxiv_rows]
    raw_s2 = {s2 for row in raw_rows if (s2 := s2_id(row))}
    require(official_s2 <= raw_s2, "Cannot reconcile frozen arXiv paper IDs with the raw publication rows")
    for row in raw_rows:
        s2 = s2_id(row)
        if arxiv_claim(row) or s2 in official_s2:
            if s2:
                arxiv_like_s2.add(s2)
            arxiv_dois.update(dois(row))
    groups = defaultdict(list)
    counts, decisions = Counter(raw_rows=len(raw_rows)), []

    def record(s2, reason, count=1):
        counts[reason] += count
        decisions.append({"arxiv_id": pid, "candidate_id": f"s2:{s2}" if s2 else "",
                          "decision": reason, "rows": count})

    for row in raw_rows:
        code = s2_id(row)
        if arxiv_claim(row):
            record(code, "raw_arxiv_claim")
        elif code in arxiv_like_s2:
            record(code, "known_s2_arxiv_alias")
        elif code is None:
            record(code, "missing_s2_id")
        else:
            groups[code].append(row)
    provisional = {}
    for code, rows in sorted(groups.items()):
        row_dois = set().union(*(dois(row) for row in rows))
        if len(row_dois) > 1:
            record(code, "conflicting_s2_doi", len(rows))
            continue
        if row_dois & arxiv_dois:
            record(code, "possible_arxiv_doi_alias", len(rows))
            continue
        normalized = [clean_candidate(row, next(iter(row_dois), None)) for row in rows]
        if any(ref["ref_arxiv_id_norm"] for ref in normalized):
            record(code, "embedded_arxiv_claim", len(rows))
            continue
        if len({identity_signature(row) for row in normalized}) > 1:
            record(code, "conflicting_s2_metadata", len(rows))
            continue
        if len(rows) > 1:
            record(code, "duplicate_s2_collapsed", len(rows) - 1)
        ref = normalized[0]
        if not ref["title_norm"]:
            record(code, "missing_title")
            continue
        provisional[code] = ref
    by_doi = Counter(r["doi_norm"] for r in provisional.values() if r["doi_norm"])
    by_title = Counter(r["title_norm"] for r in provisional.values())
    original_titles = {r["title_norm"] for r in arxiv_metadata if r["title_norm"]}
    accepted = {}
    for code, ref in provisional.items():
        if by_doi[ref["doi_norm"]] > 1:
            record(code, "ambiguous_s2_doi")
        elif ref["title_norm"] in original_titles or by_title[ref["title_norm"]] > 1:
            record(code, "possible_exact_title_alias")
        elif any(near_title(ref, other, policy["near_title_similarity"], policy["near_title_min_chars"])
                 for other in arxiv_metadata + [r for other_code, r in provisional.items() if other_code != code]):
            record(code, "possible_near_title_alias")
        else:
            accepted[f"s2:{code}"] = ref
            record(code, "added_unverified")
    require(sum(counts.values()) - counts["raw_rows"] == counts["raw_rows"], "Alias decision accounting differs")
    return accepted, dict(counts), decisions
