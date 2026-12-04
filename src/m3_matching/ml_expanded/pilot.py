"""Score a frozen 315-query Validation cohort against a larger unlabeled pool."""

from collections import Counter
import csv
from pathlib import Path
import math
import time

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from src.m3_matching.cleaning import prepare_bibtex_record
from src.m3_matching.features import pair_feature_vector
from src.m3_matching.ml_original.model import csv_report, frozen_models, memory_state
from src.m3_matching.ml_original.outputs import checked_csv, read_rankings
from src.m3_matching.ml_original.prepare import BASELINES, METHODS
from src.m3_matching.ml_original.source_qa import FEATURES, META, assert_schema, read_json, require, sha, write_json
from src.m3_matching.mrr_metrics import mean_defined, query_labels, rr_at_5

from .candidates import expanded_pool, publication_rows

ROOT = Path(__file__).resolve().parents[3]
ORIGINAL = ROOT / "outputs/m3_ml_original/original_lr14_20261204_01"
GATE_A = ROOT / "outputs/m3_ml_analysis/pipeline3_expanded_preflight_20261204_01/qa.json"
POLICY = ROOT / "configs/m3_pipeline3_expanded/protocol.json"
MODELS = ("LR14", "LGBM14")
QUERY_FIELDS = ("method", "arxiv_id", "citation_key", "label_source", "groundtruth_arxiv_id",
                "base_rank", "expanded_rank", "arxiv_count", "s2_count", "s2_above_gt")
TOP_FIELDS = ("method", "arxiv_id", "citation_key", "rank", "candidate_id", "label", "label_status", "score")


def verified_gate(gate_path, policy):
    expected = (policy["protocol"], policy["partition"], policy["query_count"], policy["sources"],
                policy["candidate_id_namespace"], policy["candidate_order"], policy["s2_label"])
    require(expected == ("M3_EXPANDED_FIXED_ARXIV_GT_VALID_PILOT_V1", "valid", 315,
                         {"manual": 150, "auto": 165}, ["arxiv:", "s2:"],
                         "freeze P1 order, then append lexically sorted S2 paper IDs", None),
            "Pilot cohort, candidate order or unlabeled S2 contract differs")
    require(policy["alias_policy"] == {
        "scope": "same citing publication", "exclude_any_arxiv_claim_or_known_s2_alias": True,
        "quarantine_shared_doi_or_exact_normalized_title": True, "near_title_similarity": 0.95,
        "near_title_min_chars": 18, "near_title_requires_same_first_author_and_year": True,
    }, "Alias policy differs from the frozen pilot")
    require(sha(gate_path) == policy["gate_a_sha256"], "Gate A manifest SHA-256 mismatch")
    gate = read_json(gate_path)
    require(gate["split_sha256"] == policy["split_sha256"] and tuple(gate["feature_columns"]) == FEATURES,
            "Gate A feature or split mismatch")
    require(set(gate["ranges"]) == {f"R{i}" for i in range(1, 6)}
            and all(item["raw_input"]["status"] == "VERIFIED" and item["expanded_status"] == "MEASURED"
                    and item["feature_probe"]["attempted"] == item["feature_probe"]["compatible"] > 0
                    for item in gate["ranges"].values()), "Gate A data not verified for all five ranges")
    return gate


def frozen_inputs(original, gate_path, policy, part="valid", saved_test=None):
    gate = verified_gate(gate_path, policy)
    require(part in ("valid", "test") and (part == "test") == (saved_test is not None),
            "Test requires a locked baseline report")
    paths = {"model_lock.json": policy["p1_model_lock_sha256"], "publication_split.csv": policy["split_sha256"]}
    lock = read_json(original / "model_lock.json")
    saved, folder = (lock["validation"], "models") if part == "valid" else (saved_test, "test")
    pair_path = f"prepared/{part}_pairs.parquet"
    pair_sha = lock["valid_sha256"] if part == "valid" else saved["test_sha256"]
    paths["prepared_manifest.json"] = lock["prepared_manifest_sha256"]
    paths[pair_path] = pair_sha
    paths.update({item["path"]: item["sha256"] for item in lock["models"].values()})
    paths.update({f"{folder}/{name}": value for name, value in saved["csv_sha256"].items()})
    require(set(paths) == {
        "model_lock.json", "publication_split.csv", "prepared_manifest.json", pair_path,
        "models/lr14_model.joblib", "models/lgbm14_model.joblib",
        f"{folder}/{part}_query_metrics.csv", f"{folder}/{part}_top5.csv",
    }, "Frozen holdout path allowlist differs")
    proof = {}
    for name, digest in paths.items():
        path = original / name
        require(path.resolve() == original.resolve() / name and sha(path) == digest,
                f"Original Validation input checksum mismatch: {name}")
        proof[name] = {"sha256": digest, "bytes": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns}
    require(lock["split_csv_sha256"] == policy["split_sha256"] and tuple(lock["features"]) == FEATURES
            and lock["evaluation"]["official_metric"] == "mrr_at_5", "Original lock disagrees with pilot")
    prepared = read_json(original / "prepared_manifest.json")
    require(prepared["partitions"][part]["sha256"] == pair_sha, "Original holdout checksum chain differs")
    with (original / "publication_split.csv").open(encoding="utf-8-sig", newline="") as stream:
        records = [row for row in csv.DictReader(stream) if row["partition"] == part]
    mapping = {row["arxiv_id"]: row for row in records}
    require(len(mapping) == len(records) == 10 and Counter(row["label_source"] for row in records) == {"manual": 5, "auto": 5},
            "Unexpected frozen Validation membership")
    return gate, lock, mapping, proof


def read_cohort(original, lock, mapping, policy, part="valid", saved_test=None):
    parquet = pq.ParquetFile(original / "prepared" / f"{part}_pairs.parquet")
    require(tuple(assert_schema(parquet).names) == META + FEATURES, "Wrong Original feature order")
    data = parquet.read().to_pandas()
    expected_pairs, expected_queries = (39_134, 462) if part == "valid" else (42_239, 400)
    require(len(data) == expected_pairs and set(data["partition"]) == {part}
            and set(data["arxiv_id"]) == set(mapping), "Unexpected Original holdout pair scope")
    saved, folder = (lock["validation"], "models") if part == "valid" else (saved_test, "test")
    checked_csv(original / folder, part, saved)
    original_queries, top5 = read_rankings(original / folder, part)
    cohort = {}
    counts = Counter()
    frozen_ids = {}
    for key, group in data.groupby(["arxiv_id", "citation_key"], sort=True):
        require(key in original_queries, "Validation query absent from Original locked CSV")
        gt, labels = query_labels(group, key)
        old = original_queries[key]
        require(int(labels.sum()) == old["positive"] and gt == old["groundtruth_arxiv_id"], "Original GT/labels differ")
        ids = list(group["ref_arxiv_id"])
        stored_ids = frozen_ids.setdefault(key[0], ids)
        require(ids == stored_ids, "Frozen arXiv order differs between queries of the publication")
        if old["positive"] == 1:
            cohort[key] = (group, gt, old)
            counts[mapping[key[0]]["label_source"]] += 1
    require(len(original_queries) == expected_queries and len(cohort) == policy["query_count"]
            and counts == policy["sources"], "Matching Validation cohort differs from protocol")
    return cohort, frozen_ids, top5


def check_source(path, evidence):
    stat = path.stat()
    require(stat.st_size == evidence["bytes"] and stat.st_mtime_ns == evidence["mtime_ns"],
            f"Gate A verified source changed size/mtime: {path.name}")


def candidate_inputs(gate, policy, mapping, arxiv_ids):
    keep, aliases, decisions, bibs, source_files = {}, {}, [], {}, []
    roles = ("arxiv_pool", "bibtex", "semantic_scholar_raw")
    for ran, summary in sorted(gate["ranges"].items()):
        pubs = {pid for pid, row in mapping.items() if row["range"] == ran}
        require(len(pubs) == 2 and {mapping[pid]["label_source"] for pid in pubs} == {"manual", "auto"},
                "Wrong Range membership in Validation")
        entries = {item["role"]: item for item in gate["input_fingerprints"]
                   if item["range"] == ran and item["role"] in roles}
        require(set(entries) == set(roles)
                and entries["semantic_scholar_raw"]["sha256"] == summary["raw_input"]["sha256"]
                and entries["semantic_scholar_raw"]["path"] == summary["raw_input"]["path"],
                "Incomplete or inconsistent Gate A source fingerprints")
        data = {}
        for role, record in entries.items():
            path = ROOT / record["path"]
            require(path.resolve() == path and path.is_relative_to(ROOT), "Untrusted Gate A metadata path")
            check_source(path, record)
            data[role] = publication_rows(path, pubs)
            source_files.append(record)
        for pid in sorted(pubs):
            keep[pid], aliases[pid], rows = expanded_pool(
                pid, data["arxiv_pool"][pid], data["semantic_scholar_raw"][pid], arxiv_ids[pid], policy["alias_policy"])
            decisions.extend(rows)
            for row in data["bibtex"][pid]:
                key = (pid, str(row.get("citation_key") or "").strip())
                require(key not in bibs, "Duplicate BibTeX key in selected publication")
                bibs[key] = row
    require(any(keep.values()), "No eligible added candidates")
    return keep, aliases, decisions, bibs, source_files


def make_vectors(cohort, keep, bibs, mapping, gate, part="valid"):
    matrices, queries = [], {}
    additional = Counter()
    start = 0
    for key, (group, gt, old) in cohort.items():
        require(key in bibs, "Selected Validation query has no verified BibTeX metadata")
        bib = prepare_bibtex_record(bibs[key])
        citation_count = group["cite_count"].unique()
        require(len(citation_count) == 1 and math.isfinite(citation_count[0]), "Inconsistent Original citation count")
        added = keep[key[0]]
        new = [pair_feature_vector(bib, ref, {"cite_count": citation_count[0]}) for ref in added.values()]
        vectors = np.concatenate((group.loc[:, list(FEATURES)].to_numpy(dtype=np.float64),
                                  np.asarray(new, dtype=np.float64).reshape((-1, len(FEATURES)))))
        require(vectors.shape == (len(group) + len(added), len(FEATURES)) and np.isfinite(vectors).all(),
                "Expanded numerical feature contract failed")
        require(not new or np.array_equal(vectors[len(group):, -1], np.repeat(citation_count[0], len(new))),
                "Expanded cite_count differs from frozen query")
        ids = [*(f"arxiv:{r}" for r in group["ref_arxiv_id"]), *added]
        labels = [*map(int, group["label"]), *([None] * len(added))]
        require(len(set(ids)) == len(ids) and labels.count(1) == 1
                and ids[labels.index(1)] == f"arxiv:{gt}", "Expanded pool changed original match or labels")
        matrices.append(vectors)
        end = start + len(ids)
        queries[key] = (ids, labels, gt, old, slice(start, end))
        start = end
        additional[mapping[key[0]]["range"]] += len(added)
    require(all(n <= gate["ranges"][ran]["pilot_additional_pairs_by_partition"][part]
                for ran, n in additional.items()), "Pilot additions exceed the Gate A Validation envelope")
    return pd.DataFrame(np.concatenate(matrices), columns=FEATURES), queries, additional


def score(matrix, models):
    require(tuple(matrix.columns) == FEATURES, "Scoring column order differs")
    scores = {name: sum(weight * matrix[feature].to_numpy() for feature, weight in weights.items())
              for name, weights in BASELINES.items()}
    scores["LR14"] = models["LR14"].predict_proba(matrix.to_numpy(dtype=np.float64))[:, 1]
    scores["LGBM14"] = models["LGBM14"].predict_proba(matrix.astype(np.float32))[:, 1]
    require(all(len(score) == len(matrix) and np.isfinite(score).all() for score in scores.values()), "Invalid model score")
    return scores


def rank_query(ids, labels, scores):
    """Rank the known positive among all candidates without assigning S2 labels."""
    original_count = sum(i.startswith("arxiv:") for i in ids)
    require(all(x in (0, 1) for x in labels[:original_count]) and all(x is None for x in labels[original_count:])
            and all(x.startswith("arxiv:") for x in ids[:original_count])
            and all(x.startswith("s2:") for x in ids[original_count:])
            and labels.count(1) == 1, "Expanded labels or candidate namespace are invalid")
    positive = labels.index(1)
    base = np.argsort(-scores[:original_count], kind="stable")
    order = np.argsort(-scores, kind="stable")
    base_rank = int(np.flatnonzero(base == positive)[0]) + 1
    expanded_rank = int(np.flatnonzero(order == positive)[0]) + 1
    added_ahead = int(np.sum(order[:expanded_rank - 1] >= original_count))
    require(expanded_rank - base_rank == added_ahead, "Positive rank changed for a reason other than pool additions")
    return base, order, base_rank, expanded_rank, added_ahead


def evaluate(scores, queries, mapping, locked_top5):
    rows, top5 = [], []
    for (pid, key), (ids, labels, gt, old, segment) in queries.items():
        for method in METHODS:
            current = scores[method][segment]
            base, order, rank, new_rank, added_ahead = rank_query(ids, labels, current)
            require(rank == old[f"{method}_rank"]
                    and [ids[i][6:] for i in base[:5]] == [r for r, _ in locked_top5[method, (pid, key)]],
                    f"Cannot reproduce the locked Original Validation ranking: {method}")
            rows.append(dict(method=method, arxiv_id=pid, citation_key=key, label_source=mapping[pid]["label_source"],
                             groundtruth_arxiv_id=gt, base_rank=rank, expanded_rank=new_rank,
                             arxiv_count=len(base), s2_count=len(ids) - len(base), s2_above_gt=added_ahead))
            for pos, i in enumerate(order[:5], 1):
                label = labels[i]
                top5.append(dict(method=method, arxiv_id=pid, citation_key=key, rank=pos, candidate_id=ids[i],
                                 label=label, label_status="unverified" if label is None else "frozen_arxiv",
                                 score=float(current[i])))
    return rows, top5


def metrics(rows):
    def summarize(group):
        result = {"queries": len(group)}
        for side in ("base", "expanded"):
            ranks = [int(row[f"{side}_rank"]) for row in group]
            result[side] = {"mrr_at_5": mean_defined(rr_at_5(rank) for rank in ranks),
                            "hit_at_1": mean_defined(float(rank == 1) for rank in ranks),
                            "hit_at_5": mean_defined(float(rank <= 5) for rank in ranks)}
        changes = [int(row["expanded_rank"]) - int(row["base_rank"]) for row in group]
        result["rank_shift"] = {"worsened": sum(x > 0 for x in changes), "unchanged": changes.count(0),
                                "improved": sum(x < 0 for x in changes), "max": max(changes, default=None),
                                "mean": mean_defined(changes)}
        return result

    report = {}
    for method in METHODS:
        group = [row for row in rows if row["method"] == method]
        by_pub = {pid: summarize([row for row in group if row["arxiv_id"] == pid])
                  for pid in sorted({row["arxiv_id"] for row in group})}
        report[method] = {
            "all": summarize(group),
            **{source: summarize([row for row in group if row["label_source"] == source])
               for source in ("manual", "auto")},
            "publication_macro": {
                side: {metric: mean_defined(r[side][metric] for r in by_pub.values())
                       for metric in ("mrr_at_5", "hit_at_1", "hit_at_5")}
                for side in ("base", "expanded")},
            "per_publication": by_pub,
        }
    return report


def run(out, protocol=POLICY, gate_path=GATE_A, original=ORIGINAL):
    start = time.perf_counter()
    require(not out.exists() and out.resolve().is_relative_to(ROOT / "outputs/m3_ml_expanded"),
            "Run must be a new directory under outputs/m3_ml_expanded")
    policy_hash = sha(protocol)
    policy = read_json(protocol)
    gate, lock, mapping, proof = frozen_inputs(original, gate_path, policy)
    cohort, original_ids, locked_top5 = read_cohort(original, lock, mapping, policy)
    keep, aliases, decisions, bibs, source_files = candidate_inputs(gate, policy, mapping, original_ids)
    matrix, queries, added = make_vectors(cohort, keep, bibs, mapping, gate)
    preflight_seconds = time.perf_counter() - start
    available, _ = memory_state()
    _, models = frozen_models(original, MODELS)
    clock = time.perf_counter()
    rows, top5 = evaluate(score(matrix, models), queries, mapping, locked_top5)
    result = metrics(rows)
    for method, report in result.items():
        require(report["all"]["base"]["mrr_at_5"] == lock["validation"]["by_method"][method]["mrr_at_5"],
                "Baseline MRR@5 differs from the locked Original")
    scoring_seconds = time.perf_counter() - clock
    require(sha(protocol) == policy_hash and sha(gate_path) == policy["gate_a_sha256"], "Protocol or Gate A manifest changed")
    for info in source_files:
        check_source(ROOT / info["path"], info)
    for name, expected in proof.items():
        path = original / name
        require(path.stat().st_mtime_ns == expected["mtime_ns"] and sha(path) == expected["sha256"],
                "Frozen Original input changed during the pilot")
    out.mkdir(parents=True, exist_ok=False)
    csv_report(out / "valid_query_metrics.csv", QUERY_FIELDS, rows)
    csv_report(out / "valid_top5.csv", TOP_FIELDS, top5)
    csv_report(out / "alias_decisions.csv", ("arxiv_id", "candidate_id", "decision", "rows"), decisions)
    with (out / "valid_query_metrics.csv").open(encoding="utf-8", newline="") as stream:
        require(metrics(list(csv.DictReader(stream))) == result, "Saved query metrics audit failed")
    write_json(out / "input_evidence.json", {"gate_a_sha256": policy["gate_a_sha256"], "protocol_sha256": policy_hash,
                                            "original_validation_files": proof, "gate_a_reused_metadata": source_files})
    _, peak = memory_state()
    write_json(out / "report.json", {
        "status": "PASS", "protocol": policy, "protocol_sha256": policy_hash,
        "queries": len(cohort), "arxiv_pairs": len(matrix) - sum(added.values()),
        "s2_pairs_unverified": sum(added.values()), "s2_candidate_keys": sum(map(len, keep.values())),
        "s2_distinct": len(set().union(*(set(pool) for pool in keep.values()))),
        "s2_pairs_by_range": dict(added), "by_publication_alias_counts": aliases, "metrics": result,
        "runtime": {"preflight_seconds": preflight_seconds, "scoring_seconds": scoring_seconds,
                    "total_seconds": time.perf_counter() - start, "peak_working_set_bytes": peak,
                    "available_before_scoring_bytes": available},
        "sha256": {name: sha(out / name) for name in ("valid_query_metrics.csv", "valid_top5.csv",
                                                     "alias_decisions.csv", "input_evidence.json")},
    })
    return result
