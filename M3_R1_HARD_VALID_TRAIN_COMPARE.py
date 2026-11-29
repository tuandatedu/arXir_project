#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Train NEW LR13/LGBM13 on Range-1 Development Train; evaluate Hard Validation ONLY.

This is a *development diagnostic*, not the official M3 Validation or blind Test.
Hard Validation publications were selected using knowledge of original Train errors.
Never accesses original valid_pairs.parquet, test_pairs.parquet, or saved old models.
Never edits input datasets or reuses the old models.

Dependencies already in the user's project .venv:
    numpy, pandas, pyarrow, scikit-learn, lightgbm, joblib

PowerShell, run from arXir_project_ML with existing .venv:
    python .\M3_R1_HARD_VALID_TRAIN_COMPARE.py `
      --prepared-dir .\outputs\r1_hardval_prepared_01 `
      --out-dir .\outputs\r1_hardval_train_compare_01 `
      --num-threads 4

Reads ONLY:
    <prepared-dir>/r1_hardval_prepared_manifest.json
    <prepared-dir>/hard_train_pairs.parquet
    <prepared-dir>/hard_valid_pairs.parquet

Outputs in a NEW folder (no overwrite):
    lr13_hardval_model.joblib, lgbm13_hardval_model.joblib,
    hardval_query_metrics.csv, hardval_top5.csv,
    hardval_feature_importance.csv, hardval_metrics.json,
    hardval_comparison.md, hardval_run_manifest.json

Note: file 'train_features_unscaled.f32' and 'train_labels.i8' are temporary and
are normally removed after successful model fitting. Do NOT call this script
with the old Range1/Global5 data directory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

PROTOCOL = "M3_R1_HARD_VALID_TRAIN_COMPARE_V1_2026-11-29"
PREP_PROTOCOL = "M3_R1_HARD_VALID_PREPARE_READONLY_V1_2026-11-29"
ORIGINAL_TRAIN_SHA256 = "50fa9d51984c7a7cb6e641cb525f93225921cbed7d99a899ff7e26be340d2d57"
FEATURES = [
    "title_levenshtein", "title_token_sort", "title_token_set",
    "title_jaccard", "title_exact", "title_len_diff_ratio",
    "author_jaccard", "author_first_match", "author_any_match",
    "year_diff", "year_exact", "year_missing", "cite_count",
]
META = ["arxiv_id", "citation_key", "ref_arxiv_id", "groundtruth_arxiv_id", "label"]
METHODS = ("B1", "B2", "B3", "LR13", "LGBM13")
MANUAL_PUB = "2609.39989"
AUTO_PUB = "2609.39546"
HOLDOUT = {MANUAL_PUB, AUTO_PUB}
EXPECTED = {
    "development_train": {"pairs": 4_174_942, "positive_pairs": 75_645, "queries": 142_007, "publications": 3662},
    "hard_validation": {"pairs": 7_200, "positive_pairs": 34, "queries": 100, "publications": 2},
}


def check(cond: bool, message: str) -> None:
    if not cond:
        raise ValueError(message)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def json_write(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def csv_write(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    cols = fieldnames if fieldnames else (list(rows[0]) if rows else ["empty"])
    with path.open("x", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="raise")
        w.writeheader()
        w.writerows(rows)


def verify_inputs(prepared: Path, out: Path):
    """Validate immutable preparation manifest + checksums before creating output."""
    import pyarrow.parquet as pq

    check(prepared.is_dir(), f"Missing prepared directory: {prepared}")
    manifest_path = prepared / "r1_hardval_prepared_manifest.json"
    check(manifest_path.is_file(), f"Missing prepared manifest: {manifest_path}")
    m = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    check(m.get("status") == "PASS" and m.get("protocol") == PREP_PROTOCOL,
          "Incorrect Hard Validation preparation protocol")
    check(m.get("selection", {}).get("manual") == MANUAL_PUB
          and m.get("selection", {}).get("automatic") == AUTO_PUB,
          "Holdout publication IDs do not match validated protocol")
    check(m.get("source_original_train", {}).get("sha256") == ORIGINAL_TRAIN_SHA256,
          "Not the audited Range-1 original Train SHA256")
    check(m.get("constraints", {}).get("must_refit_new_models_before_hard_validation") is True,
          "Manifest does not explicitly require refit")
    check(m.get("constraints", {}).get("old_valid_test_not_opened") is True,
          "Prepared split lacks old-Validation/Test isolation guarantee")
    check(m.get("constraints", {}).get("not_an_independent_test") is True,
          "Prepared split must be diagnostic, not independent test")
    check(not out.exists(), f"Output exists; choose a FRESH --out-dir: {out}")
    check(out != prepared and not out.is_relative_to(prepared),
          "Output folder must not be inside prepared-data directory")
    paths = {
        "development_train": prepared / "hard_train_pairs.parquet",
        "hard_validation": prepared / "hard_valid_pairs.parquet",
    }
    check(len({p.resolve() for p in paths.values()}) == 2, "Train and Hard Validation files overlap")
    required = set(META + FEATURES + ["partition", "doi_match"])
    schema_fingerprint = None
    for role, p in paths.items():
        check(p.is_file(), f"Missing {role} file: {p}")
        desc = m.get("partition", {}).get(role, {})
        expected = EXPECTED[role]
        check(all(int(desc.get(k, -1)) == v for k, v in expected.items()),
              f"Wrong {role} counts in prepared manifest")
        pqf = pq.ParquetFile(p)
        check(pqf.metadata.num_rows == expected["pairs"], f"Wrong {role} Parquet rows")
        fields = set(pqf.schema_arrow.names)
        check(required.issubset(fields), f"{role} missing fields {sorted(required - fields)}")
        if schema_fingerprint is None:
            schema_fingerprint = pqf.schema_arrow
        else:
            check(pqf.schema_arrow.equals(schema_fingerprint), "Train/Hard Validation schema mismatch")
        digest = sha256(p)
        check(digest == desc.get("sha256"), f"{role} SHA256 changed: refuse to run")
        print(f"[PASS] {role}: {expected['pairs']:,} pairs, SHA256 match", flush=True)
    check(int(m.get("partition", {}).get("hard_validation", {}).get("query_counts_by_publication", {}).get(MANUAL_PUB, -1)) == 20,
          "Wrong Manual Hard Validation query count")
    check(int(m.get("partition", {}).get("hard_validation", {}).get("query_counts_by_publication", {}).get(AUTO_PUB, -1)) == 80,
          "Wrong Automatic Hard Validation query count")
    return m, manifest_path, paths


def evaluate_hard_validation(frame, models):
    """Rank every query with stable original candidate order for ties."""
    import numpy as np
    import pandas as pd

    check(not frame.empty, "Empty hard-validation frame")
    frame = frame.reset_index(drop=True)
    check(frame["partition"].eq("train").all(),
          "Hard Validation originates from original Train; expected partition='train'")
    check(set(frame["arxiv_id"]) == HOLDOUT,
          "Hard Validation contains wrong publication IDs")
    check(frame["label"].isin((0, 1)).all(), "Hard Validation has invalid binary labels")
    x64 = frame[FEATURES].to_numpy(dtype=np.float64, copy=True)
    check(np.isfinite(x64).all(), "Hard Validation has non-finite feature")
    x32 = x64.astype(np.float32)
    # B1/B2 match the existing M3-model contract; B3 is new diagnostic baseline.
    scores = {
        "B1": x64[:, FEATURES.index("title_levenshtein")],
        "B2": (0.7 * x64[:, FEATURES.index("title_levenshtein")]
               + 0.2 * x64[:, FEATURES.index("author_jaccard")]
               + 0.1 * x64[:, FEATURES.index("year_exact")]),
        "B3": x64[:, FEATURES.index("title_token_set")],
        "LR13": models["LR13"].predict_proba(x64)[:, list(models["LR13"].classes_).index(1)],
        "LGBM13": models["LGBM13"].predict_proba(pd.DataFrame(x32, columns=FEATURES))[:, list(models["LGBM13"].classes_).index(1)],
    }
    for method, scr in scores.items():
        check(np.isfinite(scr).all(), f"Non-finite scores: {method}")

    queries = []
    top_rows = []
    for (pub, key), positions in frame.groupby(["arxiv_id", "citation_key"], sort=True).indices.items():
        group = frame.iloc[positions]
        refs = group["ref_arxiv_id"].astype(str).to_numpy()
        y = group["label"].to_numpy(dtype=int)
        check(len(refs) == len(set(refs)), f"Duplicate candidate {pub}/{key}")
        check(len(y) > 0 and int(y.sum()) <= 1, f"Multiple positives {pub}/{key}")
        gts = group["groundtruth_arxiv_id"].dropna().astype(str).unique()
        check(len(gts) <= 1, f"Inconsistent GT {pub}/{key}")
        gt = str(gts[0]) if len(gts) == 1 else None
        check(all(int(y[i]) == int(gt is not None and refs[i] == gt) for i in range(len(y))),
              f"GT / pair labels disagree {pub}/{key}")
        is_pos = int(y.sum())
        positive_idx = int(np.flatnonzero(y == 1)[0]) if is_pos else None
        positive_lev = float(group["title_levenshtein"].iloc[positive_idx]) if is_pos else None
        positive_exact = int(group["title_exact"].iloc[positive_idx]) if is_pos else None
        if is_pos:
            if positive_exact == 1:
                segment = "exact_title"
            elif positive_lev >= 0.95:
                segment = "near_exact_lev_ge_095"
            elif positive_lev >= 0.8:
                segment = "fuzzy_lev_080_095"
            else:
                segment = "low_title_lev_lt_080"
        elif gt is not None:
            segment = "known_gt_outside_pool"
        else:
            segment = "gt_null"
        result = {
            "arxiv_id": pub, "citation_key": key,
            "origin_by_holdout_selection": "manual" if pub == MANUAL_PUB else "automatic",
            "groundtruth_arxiv_id": gt,
            "num_candidates": len(y), "positive": is_pos,
            "known_gt_outside_pool": int(gt is not None and not is_pos),
            "difficulty_segment": segment,
            "positive_title_levenshtein": positive_lev,
            "positive_title_exact": positive_exact,
        }
        for method in METHODS:
            s = np.asarray(scores[method][positions], dtype=np.float64)
            ranked = np.argsort(-s, kind="stable")
            p = np.flatnonzero(y[ranked] == 1)
            rank = int(p[0] + 1) if len(p) else None
            rr = 1.0 / rank if rank is not None and rank <= 5 else 0.0
            max_score = float(s[ranked[0]])
            # Exact numeric equal-score groups have tie-sensitive stable ordering.
            top_ties = int(np.count_nonzero(s == max_score))
            result[method + "_rank"] = rank
            result[method + "_rr_at_5"] = rr
            result[method + "_top1_candidate"] = str(refs[ranked[0]])
            result[method + "_top1_score_tied_candidates"] = top_ties
            for k, loc in enumerate(ranked[:5], start=1):
                top_rows.append({
                    "method": method, "arxiv_id": pub,
                    "citation_key": key, "rank": k,
                    "ref_arxiv_id": str(refs[loc]),
                    "score": float(s[loc]), "label": int(y[loc]),
                    "groundtruth_arxiv_id": gt,
                })
        queries.append(result)

    check(len(queries) == 100, f"Expected 100 hard-valid queries; got {len(queries)}")
    check(sum(q["positive"] for q in queries) == 34, "Expected 34 hard-valid positives")
    check(sum(q["known_gt_outside_pool"] for q in queries) == 0, "Unexpected outside-pool GT")
    check(sum(q["arxiv_id"] == MANUAL_PUB for q in queries) == 20, "Expected 20 Manual queries")
    check(sum(q["arxiv_id"] == AUTO_PUB for q in queries) == 80, "Expected 80 Automatic queries")

    def summarize(rows):
        positive = [q for q in rows if q["positive"] == 1]
        known_null = sum(q["groundtruth_arxiv_id"] is None for q in rows)
        by_method = {}
        for m in METHODS:
            rr = [q[m + "_rr_at_5"] for q in rows]
            by_method[m] = {
                "mrr_at_5_all": math.fsum(rr) / len(rows) if rows else None,
                "mrr_at_5_positive_only": (math.fsum(q[m + "_rr_at_5"] for q in positive) / len(positive)) if positive else None,
                "top1_positive": sum(q[m + "_rank"] == 1 for q in positive),
                "hit_at_1_positive_only": sum(q[m + "_rank"] == 1 for q in positive) / len(positive) if positive else None,
                "hit_at_5_positive_only": sum(q[m + "_rr_at_5"] > 0 for q in positive) / len(positive) if positive else None,
                "top1_score_ties_all": sum(q[m + "_top1_score_tied_candidates"] > 1 for q in rows),
                "top1_score_ties_positive": sum(q[m + "_top1_score_tied_candidates"] > 1 for q in positive),
            }
        versus_b2 = {}
        for m in METHODS:
            if m == "B2":
                continue
            versus_b2[m] = {
                "positive_rr_better": sum(q[m + "_rr_at_5"] > q["B2_rr_at_5"] + 1e-12 for q in positive),
                "positive_rr_worse": sum(q[m + "_rr_at_5"] + 1e-12 < q["B2_rr_at_5"] for q in positive),
                "positive_rr_equal": sum(abs(q[m + "_rr_at_5"] - q["B2_rr_at_5"]) <= 1e-12 for q in positive),
                "fixed_b2_not_top1": sum(q["B2_rank"] != 1 and q[m + "_rank"] == 1 for q in positive),
                "broke_b2_top1": sum(q["B2_rank"] == 1 and q[m + "_rank"] != 1 for q in positive),
            }
        return {
            "queries": len(rows), "positive_queries": len(positive),
            "gt_null_queries": known_null,
            "known_gt_outside_pool": sum(q["known_gt_outside_pool"] for q in rows),
            "mrr_at_5_upper_bound_given_candidate_pool": len(positive) / len(rows) if rows else None,
            "methods": by_method, "versus_b2_positive_only": versus_b2,
        }

    report = {
        "overall": summarize(queries),
        "by_publication": {pid: summarize([q for q in queries if q["arxiv_id"] == pid]) for pid in [MANUAL_PUB, AUTO_PUB]},
        "by_positive_difficulty_segment": {
            seg: summarize([q for q in queries if q["difficulty_segment"] == seg])
            for seg in ["exact_title", "near_exact_lev_ge_095", "fuzzy_lev_080_095", "low_title_lev_lt_080"]
        },
        "warnings": [
            "Development diagnostic selected using TRAIN baseline errors; NOT an unbiased validation or test.",
            "MRR@5 all queries includes GT-null queries, which always score zero by this ranking protocol.",
            "Only 34/100 queries have positives, so theoretical all-query ceiling is 0.34.",
            "Tie-breaking follows original candidate order (stable ranking); inspect tie counts.",
            "Automatic labels are heuristic even when DOI corroborates the candidate; not independent manual ground truth.",
            "No official Validation or Test files have been opened.",
        ],
    }
    return report, queries, top_rows


def feature_importance(models):
    """Report standardized LR coefficients and LGBM feature importances; not causal."""
    lr = models["LR13"].named_steps["logisticregression"]
    gb = models["LGBM13"]
    lr_coefs = lr.coef_[0]
    split = gb.booster_.feature_importance(importance_type="split")
    gain = gb.booster_.feature_importance(importance_type="gain")
    return [{
        "feature": name,
        "lr_standardized_coefficient": float(lr_coefs[i]),
        "lr_abs_coefficient": float(abs(lr_coefs[i])),
        "lgbm_split_importance": int(split[i]),
        "lgbm_gain_importance": float(gain[i]),
    } for i, name in enumerate(FEATURES)]


def render_markdown(report: dict) -> str:
    overall = report["overall"]
    rows = [
        "# Range 1 — Hard Validation diagnostic (development only)", "",
        "**This is not the official Validation/Test; the holdout was selected using Train difficulty.**", "",
        f"Queries: **{overall['queries']}**, positives in pool: **{overall['positive_queries']}**, GT-null: **{overall['gt_null_queries']}**.",
        f"All-query MRR@5 ceiling: **{overall['mrr_at_5_upper_bound_given_candidate_pool']:.6f}**.", "",
        "| Method | All-query MRR@5 | Positive-only MRR@5 | Positive Top-1 | Top-1 ties (positive) |",
        "|---|---:|---:|---:|---:|",
    ]
    for m in METHODS:
        z = overall["methods"][m]
        rows.append(f"| {m} | {z['mrr_at_5_all']:.6f} | {z['mrr_at_5_positive_only']:.6f} | {z['top1_positive']}/{overall['positive_queries']} | {z['top1_score_ties_positive']} |")
    rows.extend(["", "## Compared with strongest pre-existing baseline B2 (on 34 positives)", "",
                 "| Method | Better RR | Worse RR | Equal RR | Fixed B2 Top-1 misses | Broke B2 Top-1 |",
                 "|---|---:|---:|---:|---:|---:|"])
    for m, z in overall["versus_b2_positive_only"].items():
        rows.append(f"| {m} | {z['positive_rr_better']} | {z['positive_rr_worse']} | {z['positive_rr_equal']} | {z['fixed_b2_not_top1']} | {z['broke_b2_top1']} |")
    rows.extend(["", "## By publication", "",
                 "| Publication | Origin | Queries | Positives | B2 MRR@5 | LR13 MRR@5 | LGBM13 MRR@5 |",
                 "|---|---|---:|---:|---:|---:|---:|"])
    for pid, row in report["by_publication"].items():
        origin = "Manual" if pid == MANUAL_PUB else "Automatic"
        rows.append(f"| {pid} | {origin} | {row['queries']} | {row['positive_queries']} | {row['methods']['B2']['mrr_at_5_all']:.6f} | {row['methods']['LR13']['mrr_at_5_all']:.6f} | {row['methods']['LGBM13']['mrr_at_5_all']:.6f} |")
    rows.extend(["", "## Important qualifications", ""])
    rows.extend(f"- {w}" for w in report["warnings"])
    rows.append("\nDo not tune using official Test, and do not present this selected hard holdout as a blind Test.")
    return "\n".join(rows) + "\n"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--prepared-dir", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--num-threads", type=int, default=4)
    p.add_argument("--batch-size", type=int, default=100_000)
    return p.parse_args()


def main():
    args = parse_args()
    check(args.num_threads >= 1, "--num-threads must be >=1")
    check(1_000 <= args.batch_size <= 500_000, "--batch-size must be 1000..500000")
    prepared = args.prepared_dir.resolve()
    out = args.out_dir.resolve()
    manifest, manifest_path, paths = verify_inputs(prepared, out)

    import numpy as np
    import pandas as pd
    import pyarrow.parquet as pq
    import joblib
    import sklearn
    import lightgbm
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler
    from lightgbm import LGBMClassifier

    valid = pd.read_parquet(paths["hard_validation"], columns=META + FEATURES + ["partition", "title_exact"])
    check(len(valid) == EXPECTED["hard_validation"]["pairs"], "Hard Validation row count mismatch")
    check(valid["label"].sum() == 34, "Hard Validation positive count mismatch")
    check(valid["partition"].eq("train").all(), "Unexpected partition marker in Hard Validation")

    out.mkdir(parents=True, exist_ok=False)
    pf = pq.ParquetFile(paths["development_train"])
    n = pf.metadata.num_rows
    x_path = out / "train_features_unscaled.f32"
    y_path = out / "train_labels.i8"
    X = np.memmap(x_path, dtype=np.float32, mode="w+", shape=(n, len(FEATURES)))
    y = np.memmap(y_path, dtype=np.int8, mode="w+", shape=(n,))
    scaler = StandardScaler()
    idx = 0
    positives = 0
    try:
        cols = ["arxiv_id", "partition", "label"] + FEATURES
        for batch in pf.iter_batches(batch_size=args.batch_size, columns=cols):
            d = batch.to_pandas()
            check(d["partition"].eq("train").all(), "Unexpected Train partition marker")
            check(not d["arxiv_id"].isin(HOLDOUT).any(), "DATA LEAKAGE: Hard Validation publication in Train")
            xb = d[FEATURES].to_numpy(dtype=np.float32, copy=True)
            yb = d["label"].to_numpy(dtype=np.int8)
            check(np.isfinite(xb).all(), "Train has non-finite features")
            check(np.isin(yb, [0, 1]).all(), "Train has non-binary labels")
            stop = idx + len(d)
            check(stop <= n, "Training row count exceeded manifest")
            X[idx:stop] = xb
            y[idx:stop] = yb
            positives += int(np.count_nonzero(yb))
            scaler.partial_fit(xb)
            idx = stop
            if idx % 1_000_000 < args.batch_size:
                print(f"[TRAIN CACHE] {idx:,}/{n:,} pairs", flush=True)
        check(idx == n, "Train scan count mismatch")
        check(positives == EXPECTED["development_train"]["positive_pairs"],
              f"Train positive count mismatch: {positives}")
        X.flush()
        y.flush()
        print(f"[PASS] Training features cached: {n:,} pairs; positives={positives:,}", flush=True)

        print("[TRAIN] Fresh LGBM13 (300 estimators, 13 features, CPU)", flush=True)
        gb = LGBMClassifier(
            boosting_type="gbdt", objective="binary", n_estimators=300,
            learning_rate=0.05, num_leaves=31, min_child_samples=100,
            reg_lambda=1.0, class_weight=None, random_state=42,
            n_jobs=args.num_threads, deterministic=True, force_col_wise=True,
            verbosity=-1,
        )
        gb.fit(X, y, feature_name=FEATURES)
        check(set(gb.classes_) == {0, 1}, "LGBM classes differ")
        joblib.dump({"model": gb, "features": FEATURES, "protocol": PROTOCOL}, out / "lgbm13_hardval_model.joblib")
        print("[PASS] Fresh LGBM13 fitted", flush=True)

        print("[TRAIN] Fresh LR13 (StandardScaler + LogisticRegression)", flush=True)
        for start in range(0, n, args.batch_size):
            stop = min(start + args.batch_size, n)
            X[start:stop] = scaler.transform(X[start:stop])
        X.flush()
        lr = LogisticRegression(solver="lbfgs", max_iter=1000, class_weight=None, random_state=42)
        lr.fit(X, y)
        check(set(lr.classes_) == {0, 1}, "LR classes differ")
        lrpipe = Pipeline([("standardscaler", scaler), ("logisticregression", lr)])
        joblib.dump({"pipeline": lrpipe, "features": FEATURES, "protocol": PROTOCOL}, out / "lr13_hardval_model.joblib")
        print("[PASS] Fresh LR13 fitted", flush=True)
    finally:
        # Release memmaps and remove only script-owned cache files.
        del X
        del y
        for temporary in (x_path, y_path):
            if temporary.exists():
                try:
                    temporary.unlink()
                except PermissionError:
                    print(f"[NOTE] Temporary file still mapped; remove manually later: {temporary}", flush=True)

    report, query_rows, top_rows = evaluate_hard_validation(valid, {"LR13": lrpipe, "LGBM13": gb})
    report["status"] = "PASS"
    report["protocol"] = PROTOCOL
    report["diagnostic_only"] = True
    report["new_models_fitted_from_development_train_only"] = True
    report["original_valid_test_not_opened"] = True
    report["inputs"] = {
        "prepared_manifest_sha256": sha256(manifest_path),
        "hard_train_sha256": manifest["partition"]["development_train"]["sha256"],
        "hard_valid_sha256": manifest["partition"]["hard_validation"]["sha256"],
    }
    report["training"] = {"features": FEATURES, "LR13": "StandardScaler + LogisticRegression",
                          "LGBM13": "LGBMClassifier, 300 estimators", "positive_pairs": positives,
                          "total_pairs": n, "num_threads": args.num_threads, "batch_size": args.batch_size}

    csv_write(out / "hardval_query_metrics.csv", query_rows)
    csv_write(out / "hardval_top5.csv", top_rows)
    csv_write(out / "hardval_feature_importance.csv", feature_importance({"LR13": lrpipe, "LGBM13": gb}))
    json_write(out / "hardval_metrics.json", report)
    (out / "hardval_comparison.md").write_text(render_markdown(report), encoding="utf-8")
    model_names = {"LR13": "lr13_hardval_model.joblib", "LGBM13": "lgbm13_hardval_model.joblib"}
    run_manifest = {
        "status": "PASS", "protocol": PROTOCOL, "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_preparation": str(manifest_path), "source_preparation_sha256": sha256(manifest_path),
        "models": {name: {"file": fn, "sha256": sha256(out / fn)} for name, fn in model_names.items()},
        "report": "hardval_metrics.json", "report_sha256": sha256(out / "hardval_metrics.json"),
        "python_dependencies": {"numpy": np.__version__, "pandas": pd.__version__,
                                "scikit_learn": sklearn.__version__, "lightgbm": lightgbm.__version__},
        "training_scope": "NEW MODELS on hard_train_pairs.parquet ONLY",
        "evaluation_scope": "hard_valid_pairs.parquet ONLY; selected from ORIGINAL Train",
        "independent_test": False, "official_range1_valid_test_opened": False,
        "note": "Never use this diagnostic score as official M3 Test MRR@5",
    }
    json_write(out / "hardval_run_manifest.json", run_manifest)
    for name in METHODS:
        z = report["overall"]["methods"][name]
        print(f"[HARD VALID] {name}: MRR@5={z['mrr_at_5_all']:.6f}; positive_top1={z['top1_positive']}/34; Q=100", flush=True)
    for name in ("LR13", "LGBM13"):
        z = report["overall"]["versus_b2_positive_only"][name]
        print(f"[VS B2] {name}: RR better={z['positive_rr_better']} worse={z['positive_rr_worse']} "
              f"fixed_top1={z['fixed_b2_not_top1']} broke_top1={z['broke_b2_top1']}", flush=True)
    print(f"[SUCCESS] Diagnostic only, no Test: {out / 'hardval_metrics.json'}", flush=True)


if __name__ == "__main__":
    main()
