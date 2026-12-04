"""Prove coverage and raw-to-precomputed equivalence on the locked five ranges."""

from collections import Counter, defaultdict
import csv
import hashlib
import math
from pathlib import Path

import pyarrow.parquet as pq

from src.m3_matching.cleaning import prepare_reference_record
from src.m3_matching.features import pair_feature_vector
from src.m3_matching.ml_original.source_qa import (
    BATCH_SIZE, FEATURES, META, assert_schema, read_json, require, sha, verified_file,
)
from src.m3_matching.references_io import enrich_references_with_doi, load_raw_reference_records

from .masking import GROUPS, SPLIT_SHA, mask_bibtex, mask_vector, verify_policy

BASELINE = "d294e925f8db9100ca5cf2b3bdb6f8efe133c0b9"
RANGES = tuple(f"range_{i}" for i in range(1, 6))
COMPARE_ABSOLUTE_TOLERANCE = 1e-12
SAMPLE_QUERIES_PER_PUBLICATION = 4
SAMPLE_AUTO_PUBLICATIONS_PER_RANGE = 48


def load_split(path, expected):
    require(sha(path) == expected, "Pipeline 1 split CSV SHA-256 mismatch")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    index = {row["arxiv_id"]: row for row in rows}
    require(len(rows) == len(index), "Duplicate publication in frozen split")
    return index


def baseline_lock(run, expected=SPLIT_SHA):
    split_path = run / "publication_split.csv"
    split = read_json(run / "split_manifest.json")
    prep = read_json(run / "prepared_manifest.json")
    models = read_json(run / "model_lock.json")
    test = read_json(run / "test_metrics.json")
    audit = read_json(run / "audit.json")
    predictions = read_json(run / "predictions_manifest.json")
    require(all(report["status"] == "PASS" for report in (split, prep, models, test, audit, predictions)),
            "Pipeline 1 artifacts are not PASS")
    require(expected == split["split_csv_sha256"] == models["split_csv_sha256"],
            "Baseline manifests disagree with the expected split")
    require(sha(run / "split_manifest.json") == prep["split_manifest_sha256"]
            == predictions["split_manifest_sha256"]
            and sha(run / "prepared_manifest.json") == models["prepared_manifest_sha256"]
            and sha(run / "model_lock.json") == test["model_lock_sha256"] == predictions["model_lock_sha256"]
            and sha(run / "test_metrics.json") == predictions["test_metrics_sha256"]
            and sha(run / "predictions_manifest.json") == audit["predictions_manifest_sha256"],
            "Pipeline 1 artifact linkage failed")
    return split, load_split(split_path, expected)


def metadata_paths(input_dir, metadata_dir, src_manifest, metadata_manifest, ran):
    origin = src_manifest[f"R{ran[-1]}"]
    records = metadata_manifest[ran]
    root = metadata_dir / ran
    paths = {"bibtex.json": verified_file(root / "bibtex.json", records["bibtex.json"])}
    enrichment = root / "references_raw_response.json"
    if enrichment.is_file():
        paths["references_raw_response.json"] = verified_file(enrichment, records[enrichment.name])
    require(origin["reference"]["sha256"] == records["references.json"]["sha256"],
            f"{ran}: Drive candidate table differs from the original snapshot")
    paths["references.json"] = verified_file(input_dir / ran / "references.json", origin["reference"])
    paths["dataset_pairs.parquet"] = verified_file(input_dir / ran / "dataset_pairs.parquet", origin["pairs"])
    return paths


def bib_index(path):
    rows = read_json(path)
    require(isinstance(rows, list), "Expected a JSON array of BibTeX entries")
    index, duplicates = {}, set()
    for raw in rows:
        pid, key = raw.get("arxiv_id"), str(raw.get("citation_key") or "").strip()
        require(isinstance(pid, str) and pid and key, "BibTeX row has no publication or citation key")
        query = pid, key
        if query in index:
            duplicates.add(query)
        index[query] = raw
    return index, duplicates


def candidate_index(ref_path, raw_path):
    references = read_json(ref_path)
    if raw_path is not None:
        raw = load_raw_reference_records(raw_path.parent)
        require(raw, "Reference DOI enrichment source is empty or unreadable")
        references = enrich_references_with_doi(references, raw)
    parents = defaultdict(dict)
    for row in references:
        if row.get("ref_arxiv_id"):
            cleaned = prepare_reference_record(row)
            ref_id = cleaned.get("ref_arxiv_id_norm") or cleaned["ref_arxiv_id"]
            parents[cleaned["arxiv_id"]].setdefault(ref_id, cleaned)
    return parents


def sampling_publications(mapping, ran):
    def order(pid):
        return hashlib.sha256(f"metadata-equivalence/{ran}/{pid}".encode()).digest()

    available = [pid for pid, row in mapping.items()
                 if row["range"] == f"R{ran[-1]}" and row["partition"] != "test"]
    manual = [pid for pid in available if mapping[pid]["label_source"] == "manual"]
    auto = [pid for pid in available if mapping[pid]["label_source"] == "auto"]
    return set(manual + sorted(auto, key=order)[:SAMPLE_AUTO_PUBLICATIONS_PER_RANGE])


def compare_features(observed, expected, fields=FEATURES):
    return [name for name in fields
            if not math.isclose(float(observed[name]), float(expected[name]),
                                rel_tol=0, abs_tol=COMPARE_ABSOLUTE_TOLERANCE)]


def raw_vector(bib, ref, count):
    return dict(zip(FEATURES, pair_feature_vector(bib, ref, {"cite_count": count}), strict=True))


def audit_range(paths, mapping, ran):
    bibs, duplicates = bib_index(paths["bibtex.json"])
    raw_references = paths.get("references_raw_response.json")
    refs = candidate_index(paths["references.json"], raw_references)
    selected = sampling_publications(mapping, ran)
    pf = pq.ParquetFile(paths["dataset_pairs.parquet"])
    assert_schema(pf)
    seen, prior, candidate_order, masks = set(), None, [], None
    sample_counts, errors, variants = Counter(), Counter(), Counter()
    mismatches = []

    def finish():
        if prior is not None and candidate_order != list(refs.get(prior[0], ())):
            errors["candidate_order_or_membership"] += 1

    for batch in pf.iter_batches(batch_size=BATCH_SIZE, columns=[*META[:4], *FEATURES]):
        cols = [batch.column(name).to_pylist() for name in ("arxiv_id", "citation_key", "ref_arxiv_id")]
        array = [batch.column(name).to_numpy() for name in FEATURES]
        for i, (pid, key, rid) in enumerate(zip(*cols)):
            query = pid, key
            if query != prior:
                finish()
                require(query not in seen, f"{ran}: non-contiguous repeated query")
                require(pid in mapping and mapping[pid]["range"] == f"R{ran[-1]}", f"{ran}: unknown publication")
                seen.add(query)
                prior, candidate_order, masks = query, [], None
                if query not in bibs:
                    errors["missing_bibtex_key"] += 1
                elif query in duplicates:
                    errors["duplicate_bibtex_key"] += 1
                elif pid in selected and sample_counts[pid] < SAMPLE_QUERIES_PER_PUBLICATION:
                    sample_counts[pid] += 1
                    masks = {group: mask_bibtex(bibs[query], group) for group in (None, *GROUPS)}
            candidate_order.append(rid)
            if masks is None or rid not in refs.get(pid, ()):
                continue
            observed = dict(zip(FEATURES, (col[i] for col in array)))
            ref, count = refs[pid][rid], observed["cite_count"]
            raw_original = raw_vector(masks[None], ref, count)
            recomputed = {group: raw_vector(masks[group], ref, count) for group in GROUPS}
            # Without the enrichment table, raw DOI is still determined when
            # the BibTeX DOI is absent. Otherwise the independent DOI feature is
            # carried over from the verified source except when masking DOI.
            full = raw_references is not None or not masks[None]["doi_norm"]
            supported = FEATURES if full else tuple(name for name in FEATURES if name != "doi_match")
            original_diff = compare_features(observed, raw_original, supported)
            for name in original_diff:
                errors[f"unmasked_mismatch/{name}"] += 1
            if original_diff and len(mismatches) < 20:
                mismatches.append({"publication": pid, "fields": original_diff})
            variants["pairs"] += 1
            variants["full_original_vector_pairs"] += int(full)
            variants[f"{mapping[pid]['label_source']}_pairs"] += 1
            for group in GROUPS:
                expected = mask_vector(observed, group)
                fields = FEATURES if group == "doi" else supported
                differences = compare_features(expected, recomputed[group], fields)
                for name in differences:
                    errors[f"masked_mismatch/{group}/{name}"] += 1
                variants[f"{group}_pairs"] += 1
                variants[f"{group}_full_vector_pairs"] += int(group == "doi" or full)
                variants[f"{group}_already_missing_pairs"] += not masks[None][f"{group}_norm"]
                variants[f"{group}_changed_pairs"] += any(observed[name] != expected[name] for name in FEATURES)
    finish()
    require(variants["manual_pairs"] and variants["auto_pairs"], f"{ran}: missing Manual or Auto evidence")
    require(all(variants[f"{group}_full_vector_pairs"] and variants[f"{group}_changed_pairs"] for group in GROUPS),
            f"{ran}: insufficient full vectors or effective masking evidence")
    return {"status": "FAIL" if errors else "PASS", "queries": len(seen), "pairs": pf.metadata.num_rows,
            "doi_reference_enrichment_verified": raw_references is not None,
            "bibtex_rows": len(bibs), "duplicate_keys_in_bibtex": len(duplicates),
            "sample_publications": len(sample_counts), "sample_queries": sum(sample_counts.values()),
            "sample_evidence": dict(variants), "errors": dict(errors), "examples": mismatches}


def check(input_dir, metadata_dir, baseline_run, policy_path, expected_split=SPLIT_SHA):
    policy = verify_policy(policy_path)
    split, mapping = baseline_lock(baseline_run, expected_split)
    src = input_dir / "drive_sources.json"
    meta = metadata_dir / "drive_metadata.json"
    origin, metadata = read_json(src)["ranges"], read_json(meta)["ranges"]
    qa_path = input_dir / "source_audit_verified.json"
    require(sha(qa_path) == split["source_audit_sha256"], "Source QA differs from Pipeline 1")
    source_qa = read_json(qa_path)
    require(source_qa["status"] == "PASS" and sha(src) == source_qa["source_manifest_sha256"],
            "Original source manifest differs from verified snapshot")
    require(set(mapping) == set(source_qa["publications"]), "Publication universe differs from baseline")
    results = {}
    for ran in RANGES:
        try:
            paths = metadata_paths(input_dir, metadata_dir, origin, metadata, ran)
            require(sha(paths["dataset_pairs.parquet"]) == split["source_pairs"][f"R{ran[-1]}"]["sha256"],
                    f"{ran}: candidate pairs differ from baseline")
            results[ran] = audit_range(paths, mapping, ran)
        except (ValueError, OSError, KeyError, TypeError) as error:
            results[ran] = {"status": "FAIL", "reason": str(error)}
        print(f"[{results[ran]['status']}] {ran} metadata equivalence", flush=True)
    return {
        "status": "PASS" if all(row["status"] == "PASS" for row in results.values()) else "FAIL",
        "baseline_commit": BASELINE, "baseline_split_sha256": expected_split,
        "masking_policy": policy, "policy_sha256": sha(policy_path),
        "source_manifest_sha256": sha(src), "metadata_manifest_sha256": sha(meta),
        "baseline_manifest_sha256": sha(baseline_run / "split_manifest.json"),
        "sampling": {"scope": "Only Train/Validation publications; complete keys/pool verified across partitions",
                     "auto_publications_per_range": SAMPLE_AUTO_PUBLICATIONS_PER_RANGE,
                     "queries_per_publication": SAMPLE_QUERIES_PER_PUBLICATION,
                     "absolute_tolerance": COMPARE_ABSOLUTE_TOLERANCE},
        "ranges": results,
    }
