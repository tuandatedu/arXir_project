"""Run the locked P1 rankers on P2 Validation and audit the A/B/C comparison."""

import argparse
import csv
import json
import math
import platform
import subprocess
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from src.m3_matching.ml_masking.masking import GROUPS, SPLIT_SHA, assignment, verify_policy
from src.m3_matching.ml_masking.prepare import PROTOCOL as MASKED_PROTOCOL
from src.m3_matching.ml_masking.prepare import QUERY_SCHEMA, masked_batch
from src.m3_matching.ml_original.model import EVAL_COLUMNS, csv_report, evaluate_models, frozen_models
from src.m3_matching.ml_original.outputs import read_rankings
from src.m3_matching.ml_original.prepare import HOLDOUT_K, METHODS, PROTOCOL as ORIGINAL_PROTOCOL
from src.m3_matching.ml_original.source_qa import FEATURES, META, assert_schema, read_json, require, sha, write_json
from src.m3_matching.mrr_metrics import (
    QUERY_COLUMNS, TOP5_COLUMNS, query_columns, rr_at_5, summarize_holdouts, summarize_methods,
)

ROOT = Path(__file__).resolve().parents[1]
P1 = ROOT / "outputs/m3_ml_original/original_lr14_20261204_01"
P2 = ROOT / "outputs/m3_ml_masking/masking_lr14_20261204_01"
MODELS = ("LR14", "LGBM14")
COMMIT = {"original": "d294e925f8db9100ca5cf2b3bdb6f8efe133c0b9",
          "masking": "90b94a7f4884201470f9eb277088a3e1cfbfb2f3"}
PINNED = {
    "original": "9b4e138724047fe448351be95d43917e556359d471515b08c18d5f5f0e0f0d8c",
    "masking": "7e74f790d1a679598478febe128ff5f24297529db2922b82f017c599fc7dd092",
}
OFFICIAL_COUNTS = (39_134, 462, 315, 147, 0)
VALID_PAIRS = "prepared/valid_pairs.parquet"
VALID_LEDGER = "prepared/valid_mask_queries.parquet"
QUERY_CSV = "cross_inference_valid_query_metrics.csv"
TOP5_CSV = "cross_inference_valid_top5.csv"
COMPARISON_CSV = "abc_valid_query_comparison.csv"
VALID_CSVS = ("valid_query_metrics.csv", "valid_top5.csv")
FILES = {
    "model_lock.json", "prepared_manifest.json", "split_manifest.json", "publication_split.csv",
    "masking_manifest.json", "source_audit.json", "masking_policy.json", VALID_PAIRS, VALID_LEDGER,
    *(f"models/{name}" for name in VALID_CSVS),
    *(f"models/{name.lower()}_model.joblib" for name in MODELS),
}


def input_path(root, name):
    require(name in FILES, f"Access outside Validation allowlist: {name}")
    path = root / name
    # A symlink or junction must not redirect a Validation read to another artifact.
    require(path.resolve() == root.resolve() / name and path.is_file(), f"Missing or redirected input: {path}")
    return path


def file_evidence(path):
    stat = path.stat()
    return {"sha256": sha(path), "size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def capture_inputs(p1, p2):
    evidence = {}

    def capture(label, root, files):
        evidence[label] = {name: file_evidence(input_path(root, name)) for name in sorted(files)}

    common = {"model_lock.json", "publication_split.csv", VALID_PAIRS} | {n for n in FILES if n.startswith("models/")}
    capture("original", p1, common | {"split_manifest.json", "prepared_manifest.json"})
    capture("masking", p2, common | {"masking_manifest.json", "source_audit.json", "masking_policy.json", VALID_LEDGER})
    return evidence


def confirm_inputs(p1, p2, evidence):
    def matches(side, name, digest):
        require(evidence[side][name]["sha256"] == digest, f"Checksum mismatch: {side}/{name}")

    for side, digest in PINNED.items():
        matches(side, "model_lock.json", digest)
        matches(side, "publication_split.csv", SPLIT_SHA)
    a = read_json(input_path(p1, "model_lock.json"))
    c = read_json(input_path(p2, "model_lock.json"))
    original = read_json(input_path(p1, "prepared_manifest.json"))
    split = read_json(input_path(p1, "split_manifest.json"))
    masking = read_json(input_path(p2, "masking_manifest.json"))
    source = read_json(input_path(p2, "source_audit.json"))
    policy_path = input_path(p2, "masking_policy.json")
    policy = verify_policy(policy_path)
    require(all(x["status"] == "PASS" for x in (a, c, original, split, masking, source)), "Frozen input is not PASS")
    require(a["protocol"] == original["protocol"] == split["protocol"] == ORIGINAL_PROTOCOL
            and c["protocol"] == masking["protocol"] == MASKED_PROTOCOL
            and a["run_id"] == split["run_id"] == p1.name and c["run_id"] == masking["run_id"] == p2.name
            and a["test_was_not_opened"] and c["test_was_not_opened"] and not c["fixture"] and not masking["fixture"],
            "Frozen run protocol mismatch")
    require(all(tuple(x["features"]) == FEATURES for x in (a, c, original, masking, split)),
            "Wrong frozen feature order")
    require(a["primary"] == c["primary"] == policy["primary"] == "LR14"
            and a["evaluation"] == split["evaluation"] == c["evaluation"] == masking["frozen_evaluation"]
            and a["evaluation"]["official_metric"] == "mrr_at_5", "Frozen evaluation protocol mismatch")
    require(a["split_csv_sha256"] == original["split_csv_sha256"] == split["split_csv_sha256"]
            == c["split_sha256"] == masking["split_sha256"] == source["baseline_split_sha256"] == SPLIT_SHA
            and split["holdout_k"] == HOLDOUT_K and split["seed"] == policy["seed"] == 42,
            "Split or seed mismatch")
    matches("original", "prepared_manifest.json", a["prepared_manifest_sha256"])
    matches("original", "split_manifest.json", original["split_manifest_sha256"])
    matches("original", "split_manifest.json", masking["baseline_manifest_sha256"])
    matches("original", "split_manifest.json", source["baseline_manifest_sha256"])
    matches("original", VALID_PAIRS, a["valid_sha256"])
    require(a["valid_sha256"] == original["partitions"]["valid"]["sha256"]
            == masking["partitions"]["valid"]["original_sha256"], "Original Validation mismatch")
    matches("masking", "masking_manifest.json", c["manifest_sha256"])
    matches("masking", "source_audit.json", masking["source_audit_sha256"])
    matches("masking", "masking_policy.json", masking["policy_sha256"])
    require(c["policy_sha256"] == source["policy_sha256"] == masking["policy_sha256"]
            and source["masking_policy"] == policy and source["baseline_commit"] == COMMIT["original"],
            "Masking policy linkage mismatch")
    matches("masking", VALID_PAIRS, masking["partitions"]["valid"]["pairs_sha256"])
    matches("masking", VALID_LEDGER, masking["partitions"]["valid"]["queries_sha256"])
    for side, lock in (("original", a), ("masking", c)):
        for model in MODELS:
            name = f"models/{model.lower()}_model.joblib"
            require(lock["models"][model]["path"] == name, f"Unexpected {side} model path: {model}")
            matches(side, name, lock["models"][model]["sha256"])
        for name in VALID_CSVS:
            matches(side, f"models/{name}", lock["validation"]["csv_sha256"][name])
    with input_path(p2, "publication_split.csv").open(encoding="utf-8-sig", newline="") as stream:
        valid = [r for r in csv.DictReader(stream) if r["partition"] == "valid"]
    mapping = {row["arxiv_id"]: row for row in valid}
    require(len(mapping) == len(valid) == 2 * HOLDOUT_K
            and set(mapping) == set(split["global_holdouts"]["valid"]), "Wrong Validation membership")
    return a, c, split["global_holdouts"]["valid"], mapping, policy


def read_pairs(path):
    parquet = pq.ParquetFile(path)
    schema = assert_schema(parquet)
    require(tuple(schema.names) == META + FEATURES
            and all(str(schema.field(name).type) == "double" for name in FEATURES), "Wrong validation schema/order")
    pairs = parquet.read().combine_chunks()
    require(set(pairs["partition"].unique().to_pylist()) == {"valid"}, "Expected exclusively Validation pairs")
    return pairs


def grouped_keys(records):
    return {(row["arxiv_id"], row["citation_key"]): row for row in records}


def compare_mask(original, masked, ledger):
    require(original.num_rows == masked.num_rows > 0, "Validation pair count differs")
    require(all(original[name].equals(masked[name]) for name in META),
            "A/B candidate order, keys, label, GT or partition mismatch")
    require(ledger.schema.equals(QUERY_SCHEMA), "Wrong mask ledger schema")
    records = ledger.to_pylist()
    by_key = grouped_keys(records)
    require(len(by_key) == len(records), "Duplicate mask ledger query")
    batch = original.to_batches()[0]
    keys = list(zip(batch.column("arxiv_id").to_pylist(), batch.column("citation_key").to_pylist()))
    require(set(keys) == set(by_key), "Mask ledger keys differ from Validation")
    coded = {key: assignment(*key) for key in by_key}
    require(all(by_key[key]["mask_group"] == group for key, group in coded.items()), "Mask ledger assignment differs")
    group_ids = np.array([GROUPS.index(coded[key]) + 1 if coded[key] else 0 for key in keys], dtype=np.int8)
    expected, changes = masked_batch(batch, group_ids)
    for name in FEATURES:
        require(np.array_equal(expected.column(name).to_numpy().view(np.uint64),
                               masked[name].chunk(0).to_numpy().view(np.uint64)), f"Mask replay differs: {name}")
    changed = {keys[i] for i in np.flatnonzero(changes)}
    require(all(by_key[key]["feature_changed"] == (key in changed) for key in by_key), "Mask ledger effective flag differs")
    return by_key


def validate_top5(rows, ranking, frame, methods):
    require(set(rows) == set(frame), "Query keys differ from Validation candidate pairs")
    for key, query in frame.items():
        candidates = query.set_index("ref_arxiv_id")
        require(candidates.index.is_unique, "Duplicate Validation candidate")
        cap = min(5, len(candidates))
        positions = {ref: i for i, ref in enumerate(candidates.index)}
        for method in methods:
            result = ranking[method, key]
            require(len(result) == cap and all(ref in candidates.index for ref, _ in result),
                    f"Wrong {method} Top-5 membership or count")
            require(all(score_a >= score_b for (_, score_a), (_, score_b) in zip(result, result[1:])),
                    f"Wrong {method} score order")
            require(all(sa != sb or positions[a] < positions[b] for (a, sa), (b, sb) in zip(result, result[1:])),
                    f"Wrong {method} tie order")
            rank = rows[key][f"{method}_rank"]
            require(rank is None or 1 <= rank <= len(candidates), f"Invalid {method} rank")
            ranked_hit = next((i for i, (ref, _) in enumerate(result, 1) if candidates.loc[ref, "label"] == 1), None)
            require(ranked_hit == (rank if rank is not None and rank <= 5 else None), f"Wrong {method} Top-5 match")


def check_comparable(rows, ledger, frame):
    require(all(set(case) == set(ledger) == set(frame) for case in rows), "A/B/C key sets differ")
    for key, mask in ledger.items():
        gt, positive = mask["groundtruth_arxiv_id"], mask["positive"]
        candidates = frame[key]
        observed_gt = candidates["groundtruth_arxiv_id"]
        consistent = observed_gt.isna().all() if gt is None else observed_gt.eq(gt).fillna(False).all()
        require(consistent and positive in (0, 1)
                and set(candidates["label"]) <= {0, 1}
                and int(candidates["label"].sum()) == positive
                and candidates["label"].eq(candidates["ref_arxiv_id"].eq(gt).astype(int)).all(),
                "Mask ledger GT/positive differs from candidate pairs")
        status = (gt, positive, int(gt is not None and not positive))
        for case in rows:
            require(tuple(case[key][field] for field in QUERY_COLUMNS[2:]) == status,
                    "A/B/C GT, label, or outside-pool status differs")


def read_saved(root, lock, ids, mapping):
    rows, ranks = read_rankings(root / "models", "valid")
    reports, macro = summarize_holdouts(list(rows.values()), METHODS, ids, mapping, HOLDOUT_K)
    locked = lock["validation"]

    def normalize_order(groups):
        return {source: {**counts, "publications": sorted(counts["publications"], key=lambda pub: pub["publication"])}
                for source, counts in groups.items()}

    require(locked["by_method"] == summarize_methods(list(rows.values()), METHODS)
            and normalize_order(locked["per_source_publication"]) == normalize_order(reports)
            and locked["publication_macro_mrr_at_5"] == macro,
            "Saved Validation CSV metrics differ from the model lock")
    return rows, ranks


def run_inference(table, models, out):
    _, records, ranked, _ = evaluate_models(table.select(EVAL_COLUMNS).to_pandas(), models)
    ranked = [r for r in ranked if r["method"] in MODELS]
    top = defaultdict(set)
    for row in ranked:
        if row["rank"] == 1:
            top[row["arxiv_id"], row["citation_key"]].add(row["ref_arxiv_id"])
    columns = query_columns(MODELS)
    query_csv_rows = []
    for row in records:
        row["top1_disagree"] = len(top[row["arxiv_id"], row["citation_key"]]) > 1
        query_csv_rows.append({name: row[name] for name in columns})
    csv_report(out / QUERY_CSV, columns, query_csv_rows)
    csv_report(out / TOP5_CSV, TOP5_COLUMNS, ranked)
    return query_csv_rows, ranked


def read_cross(out):
    with (out / QUERY_CSV).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames == list(query_columns(MODELS)), "Wrong cross-inference query CSV schema")
        rows = {}
        for row in reader:
            key = row["arxiv_id"], row["citation_key"]
            require(key not in rows, "Duplicate cross-inference query")
            row["groundtruth_arxiv_id"] = row["groundtruth_arxiv_id"] or None
            for name in ("positive", "known_gt_outside_pool"):
                row[name] = int(row[name])
            for model in MODELS:
                rk, rr = f"{model}_rank", f"{model}_rr_at_5"
                row[rk] = int(row[rk]) if row[rk] else None
                row[rr] = float(row[rr]) if row[rr] else None
                require((row[rk] is not None) == bool(row["positive"])
                        and (row[rk] is None or row[rk] > 0)
                        and row[rr] == rr_at_5(row[rk]), "Cross-inference RR does not match rank/eligibility")
            require(row["top1_disagree"] in ("True", "False"), "Invalid Top-1 disagreement value")
            row["top1_disagree"] = row["top1_disagree"] == "True"
            rows[key] = row
    rankings = defaultdict(list)
    typed = []
    with (out / TOP5_CSV).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames == list(TOP5_COLUMNS), "Wrong cross-inference Top-5 schema")
        for row in reader:
            key = row["arxiv_id"], row["citation_key"]
            method = row["method"]
            ref = row["ref_arxiv_id"]
            rank, label, score = int(row["rank"]), int(row["label"]), float(row["score"])
            group = rankings[method, key]
            require(key in rows and method in MODELS and len(group) + 1 == rank <= 5
                    and math.isfinite(score) and ref not in {item[0] for item in group},
                    "Invalid cross-inference Top-5 row")
            require(label == int(rows[key]["groundtruth_arxiv_id"] == ref), "Wrong cross-inference candidate label")
            group.append((ref, score))
            typed.append({**row, "rank": rank, "label": label, "score": score})
    return rows, rankings, typed


def group_queries(ledger, mapping):
    groups = defaultdict(list)
    for key, row in ledger.items():
        groups["all"].append(key)
        groups[mapping[key[0]]["label_source"]].append(key)
        if row["mask_group"] is None:
            groups["unselected"].append(key)
        else:
            groups["selected"].append(key)
            groups["actually_changed" if row["feature_changed"] else "selected_but_no_effect"].append(key)
    return groups


def check_no_effect(a, b, a_ranks, b_ranks, selected_groups):
    result = {}
    for group in ("unselected", "selected_but_no_effect"):
        keys = selected_groups[group]
        result[group] = {"queries": len(keys)}
        for method in MODELS:
            comparable = (f"{method}_rank", f"{method}_rr_at_5")
            mismatch = sum(any(a[key][field] != b[key][field] for field in comparable) for key in keys)
            result[group][method] = {"rank_or_rr_mismatches": mismatch,
                                     "top5_order_mismatches": sum(
                                         [ref for ref, _ in a_ranks[method, key]] !=
                                         [ref for ref, _ in b_ranks[method, key]] for key in keys)}
            require(mismatch == 0, f"No-effect invariant failed for {group}/{method}: {mismatch}")
    return result


def delta(after, before):
    return None if after is None or before is None else after - before


def compare(cases, keys):
    def transition(left, right, method):
        rank = f"{method}_rank"
        eligible = [key for key in keys if cases[left][key]["positive"]]
        diff = Counter(cases[right][key][rank] - cases[left][key][rank] for key in eligible)
        return {"rank_changed": len(eligible) - diff[0], "rank_same": diff[0],
                "rank_improved": sum(n for gap, n in diff.items() if gap < 0),
                "rank_worsened": sum(n for gap, n in diff.items() if gap > 0)}

    stats = {case: summarize_methods([rows[key] for key in keys], MODELS) for case, rows in cases.items()}
    result = {}
    for method in MODELS:
        row = {case: summary[method] for case, summary in stats.items()}
        for case in row:
            row[case]["top1_miss_queries"] = sum(cases[case][key]["positive"] == 1 and
                                                cases[case][key][f"{method}_rank"] != 1 for key in keys)
            row[case]["rr_zero_queries"] = sum(cases[case][key][f"{method}_rr_at_5"] == 0 for key in keys)
        row["B_minus_A"] = delta(row["B"]["mrr_at_5"], row["A"]["mrr_at_5"])
        row["C_minus_B"] = delta(row["C"]["mrr_at_5"], row["B"]["mrr_at_5"])
        row["rank_A_to_B"] = transition("A", "B", method)
        row["rank_B_to_C"] = transition("B", "C", method)
        result[method] = row
    return result


def check_counts(pairs, cases, scopes):
    overall = compare(cases, scopes["all"])["LR14"]["B"]
    require((pairs, overall["queries"], overall["matching_queries"], overall["gt_null_queries"],
             overall["known_gt_outside_pool"]) == OFFICIAL_COUNTS, "Unexpected Validation totals")
    for source, eligible in (("manual", 150), ("auto", 165)):
        require(sum(cases["B"][key]["positive"] for key in scopes[source]) == eligible,
                f"Unexpected {source} eligible queries")


def write_comparison(path, cases, rankings, ledger, mapping):
    """Let a tester reproduce all three MRRs without access to the frozen runs."""
    columns = (*QUERY_COLUMNS, "label_source", "mask_selected", "feature_changed",
               *(f"{case}_{model}_{field}" for case in cases for model in MODELS
                 for field in ("rank", "rr_at_5", "top1_arxiv_id")))
    rows = []
    for key in sorted(ledger):
        row = {name: cases["A"][key][name] for name in QUERY_COLUMNS}
        row.update(label_source=mapping[key[0]]["label_source"], mask_selected=ledger[key]["mask_group"] is not None,
                   feature_changed=ledger[key]["feature_changed"])
        for case, queries in cases.items():
            for model in MODELS:
                for name in ("rank", "rr_at_5"):
                    row[f"{case}_{model}_{name}"] = queries[key][f"{model}_{name}"]
                row[f"{case}_{model}_top1_arxiv_id"] = rankings[case][model, key][0][0]
        rows.append(row)
    csv_report(path, columns, rows)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, encoding="utf-8").strip("\n")


def execute(p1, p2, out):
    p1, p2, out = p1.resolve(), p2.resolve(), out.resolve()
    require(not any(out.is_relative_to(root) for root in (p1, p2)), "Output cannot be inside a frozen run")
    require(not out.exists(), f"Output already exists: {out}")
    out.mkdir(parents=True, exist_ok=False)
    capture = capture_inputs(p1, p2)
    a_lock, c_lock, ids, mapping, policy = confirm_inputs(p1, p2, capture)
    original = read_pairs(input_path(p1, VALID_PAIRS))
    masked = read_pairs(input_path(p2, VALID_PAIRS))
    ledger = compare_mask(original, masked, pq.read_table(input_path(p2, VALID_LEDGER)))
    frame = {key: rows for key, rows in masked.select(EVAL_COLUMNS).to_pandas().groupby(["arxiv_id", "citation_key"])}
    a, ranks_a = read_saved(p1, a_lock, ids, mapping)
    c, ranks_c = read_saved(p2, c_lock, ids, mapping)
    check_comparable((a, c), ledger, frame)
    for case, ranks in ((a, ranks_a), (c, ranks_c)):
        validate_top5(case, ranks, frame, MODELS)
    # Only the P1 models are loaded; the two reference cases come from saved CSV.
    checked_lock, models = frozen_models(p1, MODELS)
    require(checked_lock == a_lock, "Original model lock changed before inference")
    produced_rows, produced_ranks = run_inference(masked, models, out)
    b, ranks_b, reranked = read_cross(out)
    require(b == grouped_keys(produced_rows) and reranked == produced_ranks, "Cross CSV round-trip mismatch")
    check_comparable((a, b, c), ledger, frame)
    validate_top5(b, ranks_b, frame, MODELS)
    cases = {"A": a, "B": b, "C": c}
    scopes = group_queries(ledger, mapping)
    check_counts(masked.num_rows, cases, scopes)
    no_effect = check_no_effect(a, b, ranks_a, ranks_b, scopes)
    ranks = {"A": ranks_a, "B": ranks_b, "C": ranks_c}
    write_comparison(out / COMPARISON_CSV, cases, ranks, ledger, mapping)
    per_pub = {pid: compare(cases, [key for key in ledger if key[0] == pid]) for pid in ids}
    macros = {
        case: summarize_holdouts(list(rows.values()), MODELS, ids, mapping, HOLDOUT_K)[1]
        for case, rows in cases.items()
    }
    after = capture_inputs(p1, p2)
    require(after == capture, "Frozen Validation inputs changed during cross-inference")
    inputs = {"original_run": str(p1), "masking_run": str(p2), "pipeline_commits": COMMIT,
              "split_sha256": SPLIT_SHA, "policy": policy, "files": capture,
              "verification": "SHA-256, size and mtime matched before/after; Validation allowlist only"}
    write_json(out / "input_evidence.json", inputs)
    report = {
        "status": "PASS", "scope": "Validation only", "git_head": git("rev-parse", "HEAD"),
        "git_status": git("status", "-sb"), "train_executed": False, "test_read_or_scored": False,
        "cases": {"A": "Saved P1 model on Original Validation", "B": "P1 model on P2 Masked Validation",
                  "C": "Saved P2 model on P2 Masked Validation"},
        "pairs": masked.num_rows, "paired_query_counts": {name: len(keys) for name, keys in scopes.items()},
        "no_effect": no_effect, "scopes": {name: compare(cases, keys) for name, keys in scopes.items()},
        "per_publication": per_pub, "publication_macro_mrr_at_5": macros,
        "output_files": {name: file_evidence(out / name)
                         for name in (QUERY_CSV, TOP5_CSV, COMPARISON_CSV, "input_evidence.json")},
        "checks": ["pinned model locks, split, policy, feature order", "exact pair identity and feature masking replay",
                   "matching query and GT contracts across A/B/C", "stable ties and CSV Top-5 round-trip",
                   "no-effect rank/RR invariant", "before/after frozen Validation input SHA-256"],
        "environment": {"python": platform.python_version(), **{
            name: version(name) for name in ("numpy", "pandas", "pyarrow", "scikit-learn", "lightgbm", "joblib")}},
    }
    write_json(out / "report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--p1", type=Path, default=P1)
    parser.add_argument("--p2", type=Path, default=P2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = execute(args.p1, args.p2, args.out)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"[BLOCKED] {error}\n")
    print(json.dumps({"status": report["status"], "pairs": report["pairs"],
                      "metrics": report["scopes"]["all"], "no_effect": report["no_effect"]}, indent=2))


if __name__ == "__main__":
    main()
