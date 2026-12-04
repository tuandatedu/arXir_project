"""Verify new-run MRR@5 JSON against saved query CSVs, without scoring any data."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from src.m3_matching.ml_v3.train_validate import METHODS
from src.m3_matching.mrr_metrics import query_columns, rr_at_5, summarize_holdouts, summarize_methods


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_queries(path):
    rows = []
    keys = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(query_columns(METHODS)):
            raise ValueError(f"Unexpected query CSV columns: {path}")
        for record in reader:
            pid, key = record["arxiv_id"], record["citation_key"]
            query = pid, key
            if not pid.strip() or not key.strip() or query in keys:
                raise ValueError(f"Missing or duplicate query: {query}")
            keys.add(query)
            gt = record["groundtruth_arxiv_id"] or None
            positive = int(record["positive"])
            outside = int(record["known_gt_outside_pool"])
            if positive not in (0, 1) or (positive and gt is None) or outside != int(gt is not None and not positive):
                raise ValueError(f"Inconsistent GT and matching status for {query}")
            row = {"arxiv_id": pid, "citation_key": key, "groundtruth_arxiv_id": gt,
                   "positive": positive, "known_gt_outside_pool": outside}
            for method in METHODS:
                rank_key = f"{method}_rank"
                rr_key = f"{method}_rr_at_5"
                rank = int(record[rank_key]) if record[rank_key] else None
                if (rank is not None) != bool(positive) or (rank is not None and rank < 1):
                    raise ValueError(f"Inconsistent rank for {query}/{method}")
                actual = float(record[rr_key]) if record[rr_key] else None
                expected = rr_at_5(rank)
                # An excluded query must have a blank CSV cell, including when
                # an older report would have written a numeric zero.
                if actual != expected:
                    raise ValueError(f"Inconsistent RR@5 for {query}/{method}")
                row[rank_key], row[rr_key] = rank, expected
            rows.append(row)
    return rows


def verify_metrics(model_dir, test_dir, split_csv, manifest):
    validation = read_json(model_dir / "global5_pretest_model_lock.json")["validation"]
    test = read_json(test_dir / "global5_test_metrics.json")
    if any("mrr_at_5" not in metrics for report in (validation, test["by_method"])
           for metrics in report.values()):
        raise ValueError("Expected official MRR@5 reports from a new run")

    with split_csv.open(encoding="utf-8-sig", newline="") as stream:
        split = {row["arxiv_id"]: row for row in csv.DictReader(stream)}
    valid_rows = read_queries(model_dir / "validation_query_metrics.csv")
    test_rows = read_queries(test_dir / "global5_test_query_metrics.csv")
    for part, rows in (("valid", valid_rows), ("test", test_rows)):
        actual = Counter(row["arxiv_id"] for row in rows)
        ids = manifest["global_holdouts"][part]
        if len(ids) != len(set(ids)) or any(split[pid]["partition"] != part for pid in ids):
            raise ValueError(f"Incorrect {part} holdout membership")
        expected = Counter({pid: int(split[pid]["labeled_queries"]) for pid in ids})
        if actual != expected:
            raise ValueError(f"{part} query counts differ from the frozen split")

    groups, macro = summarize_holdouts(
        test_rows, METHODS, manifest["global_holdouts"]["test"], split, manifest["holdout_k"])
    expected_reports = (
        (validation, summarize_methods(valid_rows, METHODS), "Validation by method"),
        (test["by_method"], summarize_methods(test_rows, METHODS), "Test by method"),
        (test["per_source_publication"], groups, "Test by source/publication"),
        (test["test_publication_macro_mrr_at_5"], macro, "Test publication macro"),
    )
    for actual, expected, name in expected_reports:
        if actual != expected:
            raise ValueError(f"{name} does not match official MRR@5 from query CSVs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model-dir", "test-dir", "split", "manifest"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    verify_metrics(args.model_dir, args.test_dir, args.split, read_json(args.manifest))
    print("[PASS] Official MRR@5 verified from saved query reports")


if __name__ == "__main__":
    main()
