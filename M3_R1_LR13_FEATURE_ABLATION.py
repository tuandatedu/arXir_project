#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Range 1 LR13 feature ablation, read-only inputs, Development Train only.

Study question: which extra features help LR13 outrank the handcrafted B2?
The previous LR13 (13 features) is loaded and reproduced, NOT retrained.
Every ablated LR is freshly fitted on EXACTLY the same Development Train rows.
Evaluation uses only the already-selected Hard Validation (100 queries).

WARNING: This is development/diagnostic evidence only. The two Hard Validation
publications were selected after examining the original Train's baseline errors;
this is NOT an independent Test and MUST NOT replace the official split.

PowerShell from project root, with your existing .venv activated:
    python .\M3_R1_LR13_FEATURE_ABLATION.py `
      --prepared-dir .\outputs\r1_hardval_prepared_01 `
      --trained-dir .\outputs\r1_hardval_train_compare_01 `
      --reference-dir .\outputs\r1_hardval_eval_resume_01 `
      --out-dir .\outputs\r1_lr13_ablation_01 `
      --num-threads 4

Reads ONLY hard_train_pairs.parquet and hard_valid_pairs.parquet,
previous saved LR13 model, and prior Hard Validation result/manifest.
Does NOT read official valid_pairs.parquet, test_pairs.parquet, or Global5.
Does NOT edit any input file or overwrite existing outputs.
Dependencies: numpy, pandas, pyarrow, scikit-learn, joblib, threadpoolctl.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import math
import os
from pathlib import Path
from datetime import datetime, timezone

PROTOCOL = "M3_R1_LR13_FEATURE_ABLATION_V1_2026-11-29"
PREP_PROTOCOL = "M3_R1_HARD_VALID_PREPARE_READONLY_V1_2026-11-29"
EVAL_PROTOCOL = "M3_R1_HARD_VALID_EVAL_RESUME_V1_2026-11-29"
ORIGINAL_SHA = "50fa9d51984c7a7cb6e641cb525f93225921cbed7d99a899ff7e26be340d2d57"
MANUAL_PUB = "2609.39989"
AUTO_PUB = "2609.39546"
HOLDOUT = {MANUAL_PUB, AUTO_PUB}
FULL = (
    "title_levenshtein", "title_token_sort", "title_token_set",
    "title_jaccard", "title_exact", "title_len_diff_ratio",
    "author_jaccard", "author_first_match", "author_any_match",
    "year_diff", "year_exact", "year_missing", "cite_count",
)
B2_INPUTS = ("title_levenshtein", "author_jaccard", "year_exact")
METHODS = (
    "B1", "B2", "B3", "LR13_BASE",
    "DROP_AUTHOR_FIRST", "DROP_TITLE_LEN_DIFF", "DROP_BOTH", "LR3_B2_INPUTS",
)
VARIANTS = {
    "DROP_AUTHOR_FIRST": tuple(f for f in FULL if f != "author_first_match"),
    "DROP_TITLE_LEN_DIFF": tuple(f for f in FULL if f != "title_len_diff_ratio"),
    "DROP_BOTH": tuple(f for f in FULL if f not in {"author_first_match", "title_len_diff_ratio"}),
    "LR3_B2_INPUTS": B2_INPUTS,
}
EXPECTED_TRAIN = {"pairs": 4_174_942, "positive_pairs": 75_645,
                  "queries": 142_007, "publications": 3_662}
EXPECTED_VALID = {"pairs": 7_200, "positive_pairs": 34,
                  "queries": 100, "publications": 2}


def ensure(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def load_json(path):
    ensure(path.is_file(), f"Missing file: {path}")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def write_csv(path, rows, fieldnames=None):
    cols = list(fieldnames) if fieldnames is not None else (list(rows[0]) if rows else ["empty"])
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="raise")
        w.writeheader()
        w.writerows(rows)


def verify_inputs(prepared, trained, reference, out):
    import pyarrow.parquet as pq
    ensure(out != prepared and not out.is_relative_to(prepared), "Output inside prepared directory")
    ensure(out != trained and not out.is_relative_to(trained), "Output inside trained directory")
    ensure(out != reference and not out.is_relative_to(reference), "Output inside reference directory")
    ensure(not out.exists(), f"Output already exists; choose another --out-dir: {out}")
    ensure(prepared.is_dir() and trained.is_dir() and reference.is_dir(),
           "One or more input directories do not exist")

    prep_path = prepared / "r1_hardval_prepared_manifest.json"
    prep = load_json(prep_path)
    ensure(prep.get("status") == "PASS" and prep.get("protocol") == PREP_PROTOCOL,
           "Wrong prepared manifest protocol/status")
    ensure(prep.get("source_original_train", {}).get("sha256") == ORIGINAL_SHA,
           "Incorrect original Range 1 Train dataset")
    ensure(prep.get("selection", {}).get("manual") == MANUAL_PUB and
           prep.get("selection", {}).get("automatic") == AUTO_PUB,
           "Incorrect Hard Validation selected publications")
    flags = prep.get("constraints", {})
    for key in ("old_valid_test_not_opened", "not_an_independent_test", "must_refit_new_models_before_hard_validation"):
        ensure(flags.get(key) is True, f"Missing safety flag in prep manifest: {key}")

    paths = {"development_train": prepared / "hard_train_pairs.parquet",
             "hard_validation": prepared / "hard_valid_pairs.parquet"}
    required = set(FULL) | {"arxiv_id", "citation_key", "ref_arxiv_id",
                            "groundtruth_arxiv_id", "label", "partition"}
    for label, expected in (("development_train", EXPECTED_TRAIN),
                            ("hard_validation", EXPECTED_VALID)):
        path = paths[label]
        ensure(path.is_file(), f"Missing: {path}")
        record = prep.get("partition", {}).get(label, {})
        for field, expected_count in expected.items():
            ensure(int(record.get(field, -1)) == expected_count,
                   f"Prepared manifest {label}/{field} mismatch")
        pqf = pq.ParquetFile(path)
        ensure(pqf.metadata.num_rows == expected["pairs"], f"Parquet row count mismatch: {label}")
        cols = pqf.schema_arrow.names
        ensure(len(cols) == len(set(cols)), f"Duplicate schema fields: {label}")
        ensure(required.issubset(cols), f"Missing Parquet columns {required - set(cols)}")
        actual = digest(path)
        ensure(actual == record.get("sha256"), f"Dataset checksum changed: {path}")
        print(f"[PASS] {label}: {expected['pairs']:,} pairs, SHA256 match", flush=True)

    report_path = reference / "hardval_metrics.json"
    report = load_json(report_path)
    ensure(report.get("status") == "PASS" and report.get("protocol") == EVAL_PROTOCOL,
           "Expected an already validated evaluation-only reference report")
    ensure(report.get("diagnostic_only") is True and
           report.get("original_valid_test_not_opened") is True,
           "Reference results lack isolation guarantee")
    ensure(report.get("inputs", {}).get("hard_train_sha256") == prep["partition"]["development_train"]["sha256"],
           "Reference report points to different Training data")
    ensure(report.get("inputs", {}).get("hard_valid_sha256") == prep["partition"]["hard_validation"]["sha256"],
           "Reference report points to different Hard Validation")
    ensure(abs(report["overall"]["methods"]["LR13"]["mrr_at_5_all"] - 0.32) < 1e-12,
           "Prior LR13 MRR@5 result is unexpected")

    model_path = trained / "lr13_hardval_model.joblib"
    ensure(model_path.is_file(), f"Missing saved baseline model: {model_path}")
    ensure(digest(model_path) == report.get("inputs", {}).get("lr13_model_sha256"),
           "Saved LR13 model checksum does not match evaluated baseline")
    prior_csv = reference / "hardval_query_metrics.csv"
    ensure(prior_csv.is_file(), f"Missing baseline query CSV: {prior_csv}")
    return prep, report, paths, model_path, prior_csv, prep_path, report_path


def subset_scaler(original, selected_features):
    """Restrict the *same per-feature statistics* used in original LR13.

    StandardScaler scales each column independently. Reusing its previously fitted
    statistics for a subset is equivalent (up to numerical roundoff) to fitting a
    new StandardScaler on the same original rows and just those columns.
    """
    import numpy as np
    ids = [FULL.index(f) for f in selected_features]
    s = copy.deepcopy(original)
    for attr in ("mean_", "var_", "scale_"):
        a = getattr(s, attr, None)
        if a is not None:
            setattr(s, attr, np.asarray(a)[ids].copy())
    if hasattr(s, "feature_names_in_"):
        s.feature_names_in_ = np.asarray(selected_features)
    s.n_features_in_ = len(ids)
    return s


def fit_variant(name, feature_names, standardized_full, labels, batch_size, out, threads, full_scaler):
    import numpy as np
    import joblib
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from threadpoolctl import threadpool_limits

    indices = [FULL.index(f) for f in feature_names]
    n = len(labels)
    cache_path = out / ("TEMP_" + name + "_features.f32")
    part = np.memmap(cache_path, dtype=np.float32, mode="w+", shape=(n, len(indices)))
    try:
        for st in range(0, n, batch_size):
            end = min(st + batch_size, n)
            part[st:end] = standardized_full[st:end][:, indices]
        part.flush()
        classifier = LogisticRegression(solver="lbfgs", max_iter=1000,
                                        class_weight=None, random_state=42)
        with threadpool_limits(limits=threads):
            classifier.fit(part, labels)
        ensure(set(classifier.classes_) == {0, 1}, f"Missing binary class in {name}")
        ensure(int(classifier.n_features_in_) == len(indices), f"Wrong model dimensionality: {name}")
        pipe = Pipeline([("standardscaler", subset_scaler(full_scaler, feature_names)),
                         ("logisticregression", classifier)])
        path = out / (name + "_lr.joblib")
        joblib.dump({"pipeline": pipe, "features": list(feature_names),
                     "protocol": PROTOCOL, "training_rows": n}, path)
        print(f"[PASS] {name}: retrained {len(indices)} features, saved model", flush=True)
        return pipe, path
    finally:
        del part
        try:
            if cache_path.exists():
                cache_path.unlink()
        except PermissionError:
            print(f"[NOTE] Temp memmap in use on Windows: remove only after program exits: {cache_path}")


def rank_metrics(frame, scores):
    """Stable original-order tie breaking, same 1-positive-or-null MRR@5 protocol."""
    import numpy as np
    import math
    ensure(len(frame) == 7200, "Hard Validation rows mismatch")
    for key, value in scores.items():
        ensure(len(value) == len(frame) and np.isfinite(value).all(), f"Invalid scores: {key}")
    query_rows = []
    for (pub, citation), positions in frame.groupby(["arxiv_id", "citation_key"], sort=True).indices.items():
        group = frame.iloc[positions]
        y = group["label"].to_numpy(dtype=np.int8)
        refs = group["ref_arxiv_id"].astype(str).to_numpy()
        ensure(len(refs) == len(set(refs)), f"Duplicate candidate IDs: {pub}/{citation}")
        ensure(set(y.tolist()).issubset({0, 1}) and int(y.sum()) <= 1,
               f"Invalid labels: {pub}/{citation}")
        gts = group["groundtruth_arxiv_id"].dropna().astype(str).unique()
        ensure(len(gts) <= 1, f"Inconsistent GT: {pub}/{citation}")
        gt = str(gts[0]) if len(gts) else None
        ensure(all(int(yi) == int(gt is not None and ri == gt) for yi, ri in zip(y, refs)),
               f"Positive label mismatch: {pub}/{citation}")
        positive = int(y.sum())
        result = {"arxiv_id": str(pub), "citation_key": str(citation),
                  "source_from_selected_publication": "manual" if pub == MANUAL_PUB else "automatic",
                  "groundtruth_arxiv_id": gt, "positive": positive,
                  "num_candidates": len(y)}
        for method in METHODS:
            sc = np.asarray(scores[method][positions], dtype=np.float64)
            ranks = np.argsort(-sc, kind="stable")
            matching = np.flatnonzero(y[ranks] == 1)
            rank = int(matching[0] + 1) if len(matching) else None
            result[method + "_rank"] = rank
            result[method + "_rr_at_5"] = 1.0 / rank if rank is not None and rank <= 5 else 0.0
            result[method + "_top1_candidate"] = str(refs[ranks[0]])
            result[method + "_top1_ties"] = int(np.count_nonzero(sc == sc[ranks[0]]))
        query_rows.append(result)
    ensure(len(query_rows) == 100 and sum(r["positive"] for r in query_rows) == 34,
           "Expected 100 queries and 34 known positives")
    ensure(sum(r["arxiv_id"] == MANUAL_PUB for r in query_rows) == 20 and
           sum(r["arxiv_id"] == AUTO_PUB for r in query_rows) == 80,
           "Hard Validation publication mismatch")
    result = {}
    for method in METHODS:
        rrs = [q[method + "_rr_at_5"] for q in query_rows]
        positives = [q for q in query_rows if q["positive"]]
        result[method] = {
            "mrr_at_5_all": math.fsum(rrs) / len(rrs),
            "mrr_at_5_positive_only": math.fsum(q[method + "_rr_at_5"] for q in positives) / len(positives),
            "top1_positive": sum(q[method + "_rank"] == 1 for q in positives),
            "hit5_positive": sum(q[method + "_rank"] is not None and q[method + "_rank"] <= 5 for q in positives),
            "top1_ties_positive": sum(q[method + "_top1_ties"] > 1 for q in positives),
        }
    return query_rows, result


def paired_comparison(rows, method, baseline="LR13_BASE"):
    use = [r for r in rows if r["positive"] == 1]
    better = [r for r in use if r[method + "_rr_at_5"] > r[baseline + "_rr_at_5"] + 1e-12]
    worse = [r for r in use if r[method + "_rr_at_5"] + 1e-12 < r[baseline + "_rr_at_5"]]
    return {
        "baseline": baseline,
        "mrr_at_5_delta_all": math.fsum(r[method + "_rr_at_5"] - r[baseline + "_rr_at_5"] for r in rows) / len(rows),
        "rr_better": len(better), "rr_worse": len(worse), "rr_equal": len(use) - len(better) - len(worse),
        "fixed_baseline_not_top1": sum(r[baseline + "_rank"] != 1 and r[method + "_rank"] == 1 for r in use),
        "broke_baseline_top1": sum(r[baseline + "_rank"] == 1 and r[method + "_rank"] != 1 for r in use),
        "changed_queries": [{"arxiv_id": r["arxiv_id"], "citation_key": r["citation_key"],
                             "baseline_rank": r[baseline + "_rank"], "variant_rank": r[method + "_rank"],
                             "baseline_rr": r[baseline + "_rr_at_5"],
                             "variant_rr": r[method + "_rr_at_5"]} for r in better + worse],
    }


def verify_reproduction(query_rows, summary, previous_csv, prior_report):
    import pandas as pd
    ensure(abs(summary["LR13_BASE"]["mrr_at_5_all"] - 0.32) < 1e-12,
           "Baseline LR13 was not reproduced: expected 0.320000")
    ensure(summary["LR13_BASE"]["top1_positive"] == 32,
           "Baseline LR13 Top-1 was not reproduced: expected 32/34")
    for key in ("B1", "B2", "B3"):
        old = prior_report["overall"]["methods"][key]["mrr_at_5_all"]
        ensure(abs(summary[key]["mrr_at_5_all"] - old) < 1e-12,
               f"Reproduced baseline {key} mismatch")
    prev = pd.read_csv(previous_csv, dtype={"arxiv_id": str, "citation_key": str})
    ensure(len(prev) == 100 and not prev.duplicated(["arxiv_id", "citation_key"]).any(),
           "Reference CSV unexpectedly shaped")
    prev = prev.set_index(["arxiv_id", "citation_key"])
    for row in query_rows:
        key = (row["arxiv_id"], row["citation_key"])
        ensure(key in prev.index, f"New/unexpected citation in hard-validation set: {key}")
        ref = prev.loc[key]
        for old_method, new_method in (("B1", "B1"), ("B2", "B2"),
                                       ("B3", "B3"), ("LR13", "LR13_BASE")):
            prev_rank = ref[old_method + "_rank"]
            rank = row[new_method + "_rank"]
            ensure((pd.isna(prev_rank) and rank is None) or
                   (pd.notna(prev_rank) and rank is not None and int(prev_rank) == rank),
                   f"Ranking reproduction mismatch: {key}/{new_method}")
            ensure(abs(float(ref[old_method + "_rr_at_5"]) - row[new_method + "_rr_at_5"]) < 1e-12,
                   f"Reciprocal rank reproduction mismatch: {key}/{new_method}")
    print("[PASS] B1/B2/B3 + LR13 baseline reproduced EXACTLY for 100/100 queries", flush=True)


def render_readme(results):
    lines = [
        "# Range 1 – LR13 Feature Ablation (Hard Validation)", "",
        "**Development experiment only, not official Validation/Test.**",
        "Results were measured on a 100-query holdout selected from original Train after observing baseline errors.",
        "The same held-out publications were excluded before fitting each LR variant. Neither official Valid nor Test was read.", "",
        "## MRR@5 (all 100 labeled queries)", "",
        "| Model | Feature count | MRR@5 | Positive Top-1 (of 34) | Δ vs LR13 | Improved RR / Worse RR |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    m = results["metrics"]
    comps = results["versus_lr13"]
    for name in METHODS:
        nfeat = {"B1": 1, "B2": 3, "B3": 1, "LR13_BASE": 13}.get(name, len(VARIANTS.get(name, ())))
        z = m[name]
        delta = "—" if name == "LR13_BASE" else f"{comps[name]['mrr_at_5_delta_all']:+.6f}"
        moves = "—" if name == "LR13_BASE" else f"{comps[name]['rr_better']}/{comps[name]['rr_worse']}"
        lines.append(f"| {name} | {nfeat} | {z['mrr_at_5_all']:.6f} | {z['top1_positive']} | {delta} | {moves} |")
    lines.extend([
        "", "## How to interpret", "",
        "- Each ablation is **retrained** with that subset of features on Development Train (4,174,942 pairs).",
        "- The `LR13_BASE` comparator is the frozen, checksum-verified 13-feature LR13 from the previous run.",
        "- All variant models use the original scaler's per-column means and standard deviations. This is equivalent to rescaling the same training rows independently for each retained feature.",
        "- A drop after removing a feature **supports its usefulness on this development holdout**, not a unique causal effect. Correlated features can substitute for one another.",
        "- The LR3 model learns weights from only the same inputs used by B2. It tests whether learning weights helps even without additional features.",
        "- `gt_null` queries contribute RR=0 regardless of ranking. `doi_match` is intentionally excluded.",
        "- Because the holdout was deliberately selected for B2 difficulty, results are exploratory; an untouched publication-level test is required before generalization claims.", "",
        "## Files", "",
        "`ablation_metrics.json`: complete statistics and provenance.",
        "`ablation_query_metrics.csv`: all queries with ranks for every variant.",
        "`ablation_changed_cases.csv`: positives where at least one retrained variant differs in RR from LR13.",
        "`ablation_focus_7_cases.csv`: B2-vs-LR13 5 fixes and remaining 2 misses with ablation rankings.",
        "`ablation_models_manifest.json`: SHA256 hashes for all newly trained models and inputs.",
    ])
    return "\n".join(lines) + "\n"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--prepared-dir", type=Path, required=True)
    p.add_argument("--trained-dir", type=Path, required=True)
    p.add_argument("--reference-dir", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--num-threads", type=int, default=4)
    p.add_argument("--batch-size", type=int, default=100_000)
    return p.parse_args()


def main():
    args = parse_args()
    ensure(1 <= args.num_threads <= 32, "--num-threads must be 1..32")
    ensure(1000 <= args.batch_size <= 500_000, "--batch-size must be 1000..500000")
    prepared, trained = args.prepared_dir.resolve(), args.trained_dir.resolve()
    reference, out = args.reference_dir.resolve(), args.out_dir.resolve()
    prep, prior_report, paths, model_path, prev_csv, prep_path, report_path = verify_inputs(
        prepared, trained, reference, out)

    import numpy as np
    import pandas as pd
    import joblib
    import pyarrow.parquet as pq
    from threadpoolctl import threadpool_limits
    import sklearn

    payload = joblib.load(model_path)  # Only load trusted model created in this project.
    ensure(isinstance(payload, dict) and list(payload.get("features", [])) == list(FULL),
           "Previously saved LR13 has different feature order")
    base = payload.get("pipeline")
    ensure(base is not None and hasattr(base, "predict_proba"), "Previous model not a LR Pipeline")
    original_scaler = base.named_steps["standardscaler"]
    ensure(int(original_scaler.n_features_in_) == len(FULL) == 13,
           "Original scaler is not 13-dimensional")
    ensure(int(base.named_steps["logisticregression"].n_features_in_) == 13,
           "Original LR model is not 13-dimensional")

    valid_cols = list(dict.fromkeys(["arxiv_id", "partition", "citation_key", "ref_arxiv_id",
                                     "groundtruth_arxiv_id", "label"] + list(FULL)))
    valid = pd.read_parquet(paths["hard_validation"], columns=valid_cols)
    ensure(valid.columns.is_unique and len(valid) == 7200 and int(valid["label"].sum()) == 34,
           "Hard Validation structure differs from prepared manifest")
    ensure(valid["partition"].eq("train").all() and set(valid["arxiv_id"]) == HOLDOUT,
           "Unexpected Hard Validation publication/partition")
    ensure(valid[list(FULL)].shape == (7200, 13), "Expected 13 unique Validation feature columns")
    xvalid = valid[list(FULL)].to_numpy(dtype=np.float64, copy=True)
    ensure(np.isfinite(xvalid).all(), "Validation has NaN/Inf")

    scores = {
        "B1": xvalid[:, FULL.index("title_levenshtein")],
        "B2": 0.7*xvalid[:, FULL.index("title_levenshtein")]
              + 0.2*xvalid[:, FULL.index("author_jaccard")]
              + 0.1*xvalid[:, FULL.index("year_exact")],
        "B3": xvalid[:, FULL.index("title_token_set")],
    }
    with threadpool_limits(limits=args.num_threads):
        scores["LR13_BASE"] = base.predict_proba(xvalid)[:, list(base.classes_).index(1)]

    # Verify the frozen baseline and Baseline B1/B2/B3 BEFORE spending time on ablation fitting.
    dummy = {name: scores.get(name, scores["LR13_BASE"]) for name in METHODS}
    warmrows, warmmetrics = rank_metrics(valid, dummy)
    verify_reproduction(warmrows, warmmetrics, prev_csv, prior_report)

    train_path = paths["development_train"]
    pf = pq.ParquetFile(train_path)
    n = pf.metadata.num_rows
    ensure(n == EXPECTED_TRAIN["pairs"], "Wrong Training row count")
    out.mkdir(parents=True, exist_ok=False)
    x_path = out / "TEMP_full_scaled_features.f32"
    y_path = out / "TEMP_train_labels.i8"
    xfull = np.memmap(x_path, dtype=np.float32, mode="w+", shape=(n, 13))
    labels = np.memmap(y_path, dtype=np.int8, mode="w+", shape=(n,))
    model_files = {}
    try:
        cols = ["arxiv_id", "partition", "label"] + list(FULL)
        pointer = 0
        positives = 0
        for batch in pf.iter_batches(batch_size=args.batch_size, columns=cols):
            d = batch.to_pandas()
            ensure(d["partition"].eq("train").all(), "Input Train includes non-train partition")
            ensure(not d["arxiv_id"].isin(HOLDOUT).any(),
                   "Leakage: selected Hard Validation publication found in Training")
            b = d[list(FULL)].to_numpy(dtype=np.float32, copy=True)
            y = d["label"].to_numpy(dtype=np.int8)
            ensure(np.isfinite(b).all() and np.isin(y, [0, 1]).all(),
                   "Training contains invalid features or labels")
            end = pointer + len(d)
            ensure(end <= n, "Train rows exceed expected count")
            with threadpool_limits(limits=args.num_threads):
                xfull[pointer:end] = original_scaler.transform(b).astype(np.float32, copy=False)
            labels[pointer:end] = y
            positives += int(y.sum())
            pointer = end
            if pointer % 1_000_000 < args.batch_size:
                print(f"[TRAIN CACHE] {pointer:,}/{n:,} rows", flush=True)
        ensure(pointer == n and positives == EXPECTED_TRAIN["positive_pairs"],
               "Training count mismatch")
        xfull.flush()
        labels.flush()
        print(f"[PASS] Cached {n:,} standardized training rows / {positives:,} positives", flush=True)

        for name, features in VARIANTS.items():
            print(f"[TRAIN ABLATION] {name}: {len(features)} features, {n:,} training pairs", flush=True)
            model, saved = fit_variant(name, features, xfull, labels,
                                       args.batch_size, out, args.num_threads, original_scaler)
            with threadpool_limits(limits=args.num_threads):
                xs = valid[list(features)].to_numpy(dtype=np.float64, copy=True)
                ensure(xs.shape[1] == len(features), f"Unexpected duplicate inference features: {name}")
                scores[name] = model.predict_proba(xs)[:, list(model.classes_).index(1)]
            model_files[name] = {"file": saved.name, "sha256": digest(saved),
                                 "features": list(features), "n_features": len(features)}
            del model
    finally:
        del xfull
        del labels
        for temporary in (x_path, y_path):
            try:
                if temporary.exists():
                    temporary.unlink()
            except PermissionError:
                print(f"[NOTE] Remove leftover script-owned temp file after program exits: {temporary}")

    rows, metrics = rank_metrics(valid, scores)
    verify_reproduction(rows, metrics, prev_csv, prior_report)
    comparisons_lr = {m: paired_comparison(rows, m, "LR13_BASE") for m in METHODS if m != "LR13_BASE"}
    comparisons_b2 = {m: paired_comparison(rows, m, "B2") for m in VARIANTS}

    by_publication = {}
    for pub in sorted(HOLDOUT):
        selection = [r for r in rows if r["arxiv_id"] == pub]
        by_publication[pub] = {
            "origin": "manual" if pub == MANUAL_PUB else "automatic",
            "queries": len(selection), "positive": sum(r["positive"] for r in selection),
            "mrr_at_5": {m: math.fsum(r[m+"_rr_at_5"] for r in selection)/len(selection) for m in METHODS},
        }

    changed = [r for r in rows if r["positive"] and
               any(abs(r[m + "_rr_at_5"] - r["LR13_BASE_rr_at_5"]) > 1e-12 for m in VARIANTS)]
    focus = [r for r in rows if r["positive"] and
             (r["B2_rank"] != 1 or r["LR13_BASE_rank"] != 1)]
    # Prior run has exactly 5 corrected and 2 missed known positives here.
    ensure(len(focus) == 7 and sum(r["B2_rank"] != 1 and r["LR13_BASE_rank"] == 1 for r in focus) == 5,
           "Expected 5 LR13 fixes + 2 remaining misses; dataset/report changed")

    output = {
        "status": "PASS", "protocol": PROTOCOL,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "diagnostic_only": True, "official_valid_test_opened": False,
        "old_frozen_LR13_reused": True, "retrained_variants": list(VARIANTS),
        "train_pairs": n, "train_positive_pairs": positives,
        "hard_validation_queries": 100, "hard_validation_positives": 34,
        "mrr_at_5_ceiling": 0.34, "metrics": metrics,
        "versus_lr13": comparisons_lr, "versus_b2": comparisons_b2,
        "by_publication": by_publication,
        "feature_sets": {k: list(v) for k,v in VARIANTS.items()},
        "input_sha256": {"prepared_manifest": digest(prep_path),
                         "hard_train": prep["partition"]["development_train"]["sha256"],
                         "hard_valid": prep["partition"]["hard_validation"]["sha256"],
                         "old_lr13_model": digest(model_path),
                         "old_eval_report": digest(report_path)},
        "limitations": [
            "The Hard Validation publications were deliberately chosen based on original Train difficulty.",
            "Do not present the ablation ranking as independent Test or optimize official Test.",
            "Automated DOI-based labels are not independently manual-adjudicated.",
            "GT-null RR=0 in the official-style ranking metric, regardless of correct abstention.",
            "Small sample (34 positives; 16 Automatic positives) and tie-sensitive results.",
            "Ablation results indicate model reliance but do not uniquely prove causal feature attribution.",
        ],
    }
    write_csv(out / "ablation_query_metrics.csv", rows)
    write_csv(out / "ablation_changed_cases.csv", changed,
              fieldnames=list(rows[0].keys()))
    write_csv(out / "ablation_focus_7_cases.csv", focus,
              fieldnames=list(rows[0].keys()))
    write_json(out / "ablation_metrics.json", output)
    (out / "ablation_comparison.md").write_text(render_readme(output), encoding="utf-8")
    write_json(out / "ablation_models_manifest.json", {
        "status": "PASS", "protocol": PROTOCOL,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "model_files": model_files,
        "metrics_sha256": digest(out / "ablation_metrics.json"),
        "source_prepared_manifest_sha256": digest(prep_path),
        "reference_lr13_model_sha256": digest(model_path),
        "scikit_learn_version": sklearn.__version__,
        "refit_scope": "Development Train ONLY; each variant learned from scratch, no label leakage from selected holdout",
    })
    for method in METHODS:
        z = metrics[method]
        extra = "" if method == "LR13_BASE" else f"; delta_vs_LR13={z['mrr_at_5_all']-metrics['LR13_BASE']['mrr_at_5_all']:+.6f}"
        print(f"[ABLATION] {method}: MRR@5={z['mrr_at_5_all']:.6f}; positive_top1={z['top1_positive']}/34{extra}", flush=True)
    for method in VARIANTS:
        z = comparisons_lr[method]
        print(f"[VS LR13] {method}: RR better={z['rr_better']} worse={z['rr_worse']}; "
              f"fixed_top1={z['fixed_baseline_not_top1']} broke_top1={z['broke_baseline_top1']}",flush=True)
    print(f"[SUCCESS] Ablation completed, NO official Test: {out / 'ablation_metrics.json'}",flush=True)


if __name__ == "__main__":
    main()
