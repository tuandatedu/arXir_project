"""Verify the five immutable Original candidate-pair datasets before split and fit."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import json
import re

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from src.common.ids import normalize_arxiv_id
from src.m3_matching.features import feature_names

FEATURES = (
    "title_levenshtein", "title_token_sort", "title_token_set", "title_jaccard",
    "title_exact", "title_len_diff_ratio", "author_jaccard", "author_first_match",
    "author_any_match", "year_diff", "year_exact", "year_missing", "doi_match", "cite_count",
)
META = ("arxiv_id", "partition", "citation_key", "ref_arxiv_id", "groundtruth_arxiv_id", "label")
RANGES = tuple(f"R{i}" for i in range(1, 6))
PARTITIONS = ("train", "valid", "test")
BATCH_SIZE = 65_536


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, content):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(content, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def verified_file(path, evidence):
    require(path.is_file(), f"Missing source: {path}")
    expected = evidence["sha256"]
    require(re.fullmatch(r"[a-f0-9]{64}", expected), f"Missing or invalid checksum: {path}")
    require(path.stat().st_size == int(evidence["size_bytes"]) and sha(path) == expected,
            f"Source checksum or size mismatch: {path}")
    return path


def reference_pools(path):
    pools = defaultdict(set)
    for row in read_json(path):
        raw = row.get("ref_arxiv_id")
        if isinstance(raw, str) and raw.strip():
            pools[row["arxiv_id"]].add(normalize_arxiv_id(raw))
    return pools


def assert_schema(parquet):
    require(tuple(feature_names()) == FEATURES, "Canonical M3 feature order changed")
    schema = parquet.schema_arrow
    require(all(name in schema.names for name in META + FEATURES), "Missing required metadata or feature column")
    require(tuple(name for name in schema.names if name in FEATURES) == FEATURES, "Source feature order differs")
    require(all(pa.types.is_floating(schema.field(name).type) for name in FEATURES), "Expected floating feature columns")
    require(pa.types.is_integer(schema.field("label").type), "Expected integer label column")
    require(all(pa.types.is_string(schema.field(name).type) for name in META[:-1]), "Expected string IDs and partition")
    return schema


def range_audit(root, ran, evidence, auto_list):
    folder = root / ("range_" + ran[1:])
    pairs = verified_file(folder / "dataset_pairs.parquet", evidence["pairs"])
    report_path = verified_file(folder / "dataset_report.json", evidence["report"])
    refs = reference_pools(verified_file(folder / "references.json", evidence["reference"]))
    manual = {item["publication"] for item in evidence["manual_files"]}
    auto = set(auto_list)
    require(len(manual) == len(evidence["manual_files"]) and len(auto) == len(auto_list), f"{ran}: duplicate provenance")
    require(manual.isdisjoint(auto), f"{ran}: Manual and Auto provenance overlap")
    require(len(manual) >= 5, f"{ran}: less than five Manual publications")
    require(len(auto) >= max(2, (len(set(refs) - manual) + 9) // 10), f"{ran}: Automatic labeling quota not met")
    report = read_json(report_path)
    require(report["automatic_labeling_complete"] is True, f"{ran}: source reports incomplete Auto labeling")
    pf = pq.ParquetFile(pairs)
    schema = assert_schema(pf)
    doi_counts = {origin: {str(label): Counter() for label in (0, 1)} for origin in ("manual", "auto")}
    manual_ids = pa.array(sorted(manual), type=pa.string())
    publications = {}
    seen = set()
    query_counts = defaultdict(Counter)
    pair_counts = defaultdict(Counter)
    current, candidates, current_gt, current_partition, current_source = None, set(), None, None, None
    matches = 0

    def finish_query():
        if current is not None:
            entry = publications[current[0]]
            entry["queries"] += 1
            entry["matching_queries"] += matches
            entry["gt_null_queries"] += current_gt is None
            entry["outside_pool_queries"] += current_gt is not None and not matches
            counter = query_counts[current_source, current_partition]
            counter["queries_with_pairs"] += 1
            counter["match"] += matches
            counter["gt_outside_candidate_pool"] += current_gt is not None and not matches
            require(matches <= 1, f"{ran}: multiple positives for one query")

    for batch in pf.iter_batches(batch_size=BATCH_SIZE, columns=list(META + FEATURES)):
        labels = batch.column("label").to_numpy()
        require(np.isin(labels, [0, 1]).all(), f"{ran}: labels must be 0/1")
        for name in FEATURES:
            require(np.isfinite(batch.column(name).to_numpy()).all(), f"{ran}: non-finite {name}")
        doi = batch.column("doi_match").to_numpy()
        require(np.isin(doi, [-1, 0, 1]).all(), f"{ran}: unexpected DOI encoding")
        mask = pc.is_in(batch.column("arxiv_id"), value_set=manual_ids).to_numpy(zero_copy_only=False)
        for origin, take in (("manual", mask), ("auto", ~mask)):
            for label in (0, 1):
                observed = np.bincount((doi[take & (labels == label)] + 1).astype(int), minlength=3)
                doi_counts[origin][str(label)].update({str(i - 1): int(n) for i, n in enumerate(observed)})
        values = [batch.column(name).to_pylist() for name in META[:-1]]
        for pid, part, key, ref, gt, label in zip(*values, labels):
            require(pid and key and key.strip() and ref and part in PARTITIONS, f"{ran}: bad query or partition")
            require(ref in refs.get(pid, ()), f"{ran}: non-arXiv or foreign reference in candidate pool")
            require(int(label) == int(gt is not None and ref == gt), f"{ran}: GT/label mismatch")
            query = (pid, key)
            if query != current:
                finish_query()
                require(query not in seen, f"{ran}: non-contiguous repeated query")
                seen.add(query)
                require(pid in manual or pid in auto, f"{ran}: publication lacking label provenance")
                source = "manual" if pid in manual else "auto"
                current, current_gt, current_source, current_partition = query, gt, source, part
                candidates, matches = set(), 0
                entry = publications.setdefault(pid, dict(
                    range=ran, source=source, old_partition=part, queries=0, pairs=0,
                    matching_queries=0, gt_null_queries=0, outside_pool_queries=0))
                require(entry["old_partition"] == part, f"{ran}: publication crosses source partitions")
            require(part == current_partition and gt == current_gt, f"{ran}: inconsistent query GT/partition")
            require(ref not in candidates, f"{ran}: duplicate reference in query")
            candidates.add(ref)
            matches += int(label)
            publications[pid]["pairs"] += 1
            pair_counts[part]["total"] += 1
            pair_counts[part]["positive" if label else "negative"] += 1
    finish_query()

    require(set(publications) == manual | auto, f"{ran}: Parquet and label-folder publication sets differ")
    require(len(publications) == report["publications_with_labels"], f"{ran}: publication count differs from report")
    require(len(seen) == report["queries_with_candidate_pairs"], f"{ran}: query count differs from report")
    require(all(pair_counts[p] == Counter(report["pairs"][p]) for p in PARTITIONS), f"{ran}: pair counts differ from report")
    for source, report_key in (("manual", "manual"), ("auto", "automatic")):
        for part in PARTITIONS:
            expected = report["query_breakdown_by_source_and_split"][report_key][part]
            actual = query_counts[source, part]
            require(all(actual[k] == expected[k] for k in
                        ("queries_with_pairs", "match", "gt_outside_candidate_pool")),
                    f"{ran}: query counts differ for source {source}, partition {part}")
    require(all(publications[pid]["matching_queries"] >= 20 for pid in manual),
            f"{ran}: Manual publication below 20 matching queries")
    require(sum(publications[pid]["matching_queries"] for pid in manual) >= 100,
            f"{ran}: Manual pool below 100 matching queries")
    return {
        "status": "PASS", "pairs_sha256": evidence["pairs"]["sha256"],
        "bytes": pairs.stat().st_size, "pairs": pf.metadata.num_rows,
        "queries": len(seen), "publications": len(publications),
        "queries_report_total": report["queries_total"],
        "queries_report_not_in_pairs": report["queries_omitted_from_pairs"],
        "manual_publications": len(manual), "auto_publications": len(auto),
        "manual_matching_queries": sum(publications[pid]["matching_queries"] for pid in manual),
        "auto_matching_queries": sum(publications[pid]["matching_queries"] for pid in auto),
        "features": list(FEATURES), "schema": {field.name: str(field.type) for field in schema},
        "doi_match_pair_counts": doi_counts,
    }, publications


def audit_sources(root):
    source_path = root / "drive_sources.json"
    auto_path = root / "automatic_publications.json"
    evidence = read_json(source_path)["ranges"]
    autos = read_json(auto_path)
    require(set(evidence) == set(autos) == set(RANGES), "Exactly five Range sources are required")
    details, results, blockers = {}, {}, []
    for ran in RANGES:
        try:
            detail, pubs = range_audit(root, ran, evidence[ran], autos[ran])
            collisions = set(results) & pubs.keys()
            require(not collisions, f"{ran}: {len(collisions)} publications collide across Ranges")
            details[ran] = detail
            results.update(pubs)
        except (OSError, ValueError, KeyError) as exc:
            details[ran] = {"status": "FAIL", "reason": str(exc)}
            blockers.append(str(exc))
        print(f"[{details[ran]['status']}] {ran} {details[ran].get('reason', 'source QA')}", flush=True)
    return {
        "status": "FAIL" if blockers else "PASS", "blockers": blockers, "ranges": details,
        "source_manifest_sha256": sha(source_path), "automatic_provenance_sha256": sha(auto_path),
        "publications": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    require(not args.out.exists(), "Refusing to overwrite source QA report")
    result = audit_sources(args.input_dir)
    write_json(args.out, result)
    if result["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
