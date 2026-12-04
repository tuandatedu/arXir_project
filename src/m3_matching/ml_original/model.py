"""Train LR14 and LightGBM14, then evaluate the frozen primary exactly once."""

from collections import Counter
import csv
import ctypes
import platform
import shutil
import time

import joblib
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import sklearn
from lightgbm import LGBMClassifier, __version__ as lightgbm_version
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from src.m3_matching.mrr_metrics import (
    TOP5_COLUMNS, format_mrr, query_columns, query_labels, rr_at_5, summarize_holdouts,
    summarize_methods,
)

from .prepare import BASELINES, HOLDOUT_K, LGBM_PARAMETERS, LR_PARAMETERS, METHODS, PRIMARY, PROTOCOL, code_version
from .source_qa import BATCH_SIZE, FEATURES, META, assert_schema, read_json, require, sha, write_json

EVAL_COLUMNS = [name for name in META if name != "partition"] + list(FEATURES)


def csv_report(path, columns, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def snapshot(run, parts):
    split_path = run / "split_manifest.json"
    prepared_path = run / "prepared_manifest.json"
    split, prepared = read_json(split_path), read_json(prepared_path)
    require(split["status"] == prepared["status"] == "PASS", "Frozen prepare failed")
    require(split["protocol"] == prepared["protocol"] == PROTOCOL, "Wrong Original protocol")
    require(split["run_id"] == run.name, "Run ID differs from frozen manifest")
    require(split["features"] == prepared["features"] == list(FEATURES), "Feature contract changed")
    require(split["code"]["sha256"] == code_version()["sha256"], "Frozen pipeline code changed")
    require(sha(split_path) == prepared["split_manifest_sha256"], "Split manifest changed")
    ledger = run / "publication_split.csv"
    require(sha(ledger) == split["split_csv_sha256"] == prepared["split_csv_sha256"], "Split CSV changed")
    with ledger.open(encoding="utf-8-sig", newline="") as stream:
        mapping = {row["arxiv_id"]: row for row in csv.DictReader(stream)}
    policy = split["evaluation"]
    require(policy["primary"] == PRIMARY and policy["methods"] == list(METHODS), "Primary policy changed")
    require(policy["lr_parameters"] == LR_PARAMETERS and policy["lgbm_parameters"] == LGBM_PARAMETERS
            and policy["baselines"] == BASELINES,
            "Frozen hyperparameters changed")
    for part in parts:
        expected = prepared["partitions"][part]
        path = run / "prepared" / f"{part}_pairs.parquet"
        require(sha(path) == expected["sha256"], f"Frozen {part} data changed")
        schema = assert_schema(pq.ParquetFile(path))
        require(tuple(schema.names) == META + FEATURES, f"Wrong prepared {part} schema")
    return split, prepared, mapping


def memory_state():
    if platform.system() != "Windows":
        try:
            import psutil
            ram = psutil.virtual_memory()
            return int(ram.available), None
        except ImportError:
            return None, None

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in
            ("total", "available", "page_total", "page_free", "virt_total", "virt_free", "extended")
        ]

    class MemoryCounters(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
            (name, ctypes.c_size_t) for name in
            ("peak", "working", "quota_peak_paged", "quota_paged", "quota_peak_nonpaged",
             "quota_nonpaged", "page", "peak_page")
        ]

    status, counters = MemoryStatus(), MemoryCounters()
    status.length, counters.size = ctypes.sizeof(status), ctypes.sizeof(counters)
    driver = ctypes.windll
    available = status.available if driver.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    peak = (counters.peak if driver.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(-1), ctypes.byref(counters), counters.size) else None)
    return available, peak


def evaluate_models(pairs, models):
    if pairs.empty:
        return summarize_methods([], METHODS), [], [], {}
    require(not pairs[["arxiv_id", "citation_key"]].isna().any().any(), "Invalid evaluation query key")
    require(tuple(name for name in pairs if name in FEATURES) == FEATURES, "Wrong evaluation feature order")
    matrix = pairs.loc[:, list(FEATURES)]
    require(np.isfinite(matrix).all().all(), "Invalid evaluation feature")
    scores = {
        **{name: sum(weight * pairs[feature].to_numpy() for feature, weight in weights.items())
           for name, weights in BASELINES.items()},
        "LR14": models["LR14"].predict_proba(matrix.to_numpy(dtype=np.float64))[:, 1],
        "LGBM14": models["LGBM14"].predict_proba(matrix.astype(np.float32))[:, 1],
    }
    require(all(np.isfinite(vals).all() for vals in scores.values()), "Invalid evaluation score")
    rows, top5, doi_of_match = [], [], {}
    for (pid, key), positions in pairs.groupby(["arxiv_id", "citation_key"], sort=True).indices.items():
        group = pairs.iloc[positions]
        gt, labels = query_labels(group, (pid, key))
        pos = int(labels.sum())
        refs = group["ref_arxiv_id"].tolist()
        row = {"arxiv_id": pid, "citation_key": key, "groundtruth_arxiv_id": gt,
               "positive": pos, "known_gt_outside_pool": int(gt is not None and not pos)}
        if pos:
            doi_of_match[pid, key] = int(group["doi_match"].iloc[np.flatnonzero(labels)[0]])
        best = set()
        for method in METHODS:
            score = scores[method][positions]
            order = np.argsort(-score, kind="stable")
            rank = int(np.flatnonzero(labels[order] == 1)[0]) + 1 if pos else None
            row[f"{method}_rr_at_5"], row[f"{method}_rank"] = rr_at_5(rank), rank
            best.add(refs[order[0]])
            for n, i in enumerate(order[:5], 1):
                top5.append(dict(method=method, arxiv_id=pid, citation_key=key, rank=n,
                                 ref_arxiv_id=refs[i], label=int(labels[i]), score=float(score[i])))
        row["top1_disagree"] = len(best) > 1
        rows.append(row)
    return summarize_methods(rows, METHODS), rows, top5, doi_of_match


def evaluation_report(pairs, models, split, mapping, part, output):
    methods, rows, ranked, doi = evaluate_models(pairs, models)
    groups, macro = summarize_holdouts(rows, METHODS, split["global_holdouts"][part], mapping, HOLDOUT_K)
    csv_report(output / f"{part}_query_metrics.csv", query_columns(METHODS), rows)
    csv_report(output / f"{part}_top5.csv", TOP5_COLUMNS, ranked)
    for method, stats in methods.items():
        print(f"[{part.upper()}] {method}: MRR@5={format_mrr(stats['mrr_at_5'])}, "
              f"matching_queries={stats['matching_queries']}", flush=True)
    doi_match_counts = {source: dict(Counter(str(value) for (pid, _), value in doi.items()
                                           if mapping[pid]["label_source"] == source))
                        for source in ("manual", "auto")}
    return {
        "by_method": methods, "per_source_publication": groups, "publication_macro_mrr_at_5": macro,
        "top5_misses_on_matching_queries": {
            method: sum(row["positive"] == 1 and row[f"{method}_rank"] > 5 for row in rows)
            for method in METHODS},
        "top1_disagreement_queries": sum(row["top1_disagree"] for row in rows),
        "doi_match_values_on_positives_by_source": doi_match_counts,
        "csv_sha256": {name: sha(output / name)
                       for name in (f"{part}_query_metrics.csv", f"{part}_top5.csv")},
    }


def disk_backed_fit(run, n, num_threads):
    out = run / "models"
    raw = out / "temporary_training_features.f32"
    encoded = out / "temporary_training_labels.i8"
    X = np.memmap(raw, dtype=np.float32, mode="w+", shape=(n, len(FEATURES)))
    y = np.memmap(encoded, dtype=np.int8, mode="w+", shape=(n,))
    scaler = StandardScaler()
    start = time.perf_counter()
    ptr = 0
    try:
        pf = pq.ParquetFile(run / "prepared/train_pairs.parquet")
        for batch in pf.iter_batches(batch_size=BATCH_SIZE, columns=[*FEATURES, "label"]):
            frame = batch.to_pandas()
            count = len(frame)
            features = frame[list(FEATURES)].to_numpy(dtype=np.float32)
            labels = frame["label"].to_numpy()
            require(np.isfinite(features).all() and np.isin(labels, [0, 1]).all(), "Invalid Train features or labels")
            X[ptr:ptr + count], y[ptr:ptr + count] = features, labels
            scaler.partial_fit(features)
            ptr += count
        require(ptr == n and set(np.unique(y)) == {0, 1}, "Invalid Train rows or label classes")
        cache_seconds = time.perf_counter() - start
        X.flush()
        y.flush()
        with threadpool_limits(limits=num_threads):
            gb = LGBMClassifier(**LGBM_PARAMETERS, n_jobs=num_threads)
            start = time.perf_counter()
            print(f"[TRAIN] LightGBM14, {n:,} candidate pairs", flush=True)
            gb.fit(X, y, feature_name=list(FEATURES))
            gb_seconds = time.perf_counter() - start
            _, gb_peak = memory_state()
            joblib.dump({"model": gb, "features": list(FEATURES)}, out / "lgbm14_model.joblib")
            for first in range(0, n, BATCH_SIZE):
                last = min(first + BATCH_SIZE, n)
                X[first:last] = scaler.transform(X[first:last])
            X.flush()
            lr = LogisticRegression(**LR_PARAMETERS)
            start = time.perf_counter()
            print("[TRAIN] Standardized LR14", flush=True)
            lr.fit(X, y)
            lr_seconds = time.perf_counter() - start
            _, lr_peak = memory_state()
            pipeline = Pipeline([("standardscaler", scaler), ("logisticregression", lr)])
            joblib.dump({"model": pipeline, "features": list(FEATURES)}, out / "lr14_model.joblib")
        return {"LR14": pipeline, "LGBM14": gb}, {
            "cache_seconds": round(cache_seconds, 4),
            "LR14": {"fit_seconds": round(lr_seconds, 4), "peak_process_bytes_after_fit": lr_peak,
                     "iterations": int(lr.n_iter_[0])},
            "LGBM14": {"fit_seconds": round(gb_seconds, 4), "peak_process_bytes_after_fit": gb_peak,
                       "trees": int(gb.n_estimators_)},
            "peak_scope": "Windows cumulative Python process peak working set; null if unavailable",
        }
    finally:
        del X, y
        for path in (raw, encoded):
            path.unlink(missing_ok=True)


def train(run):
    out = run / "models"
    require(not out.exists(), "Refusing to overwrite Original models")
    split, prepared, mapping = snapshot(run, ("train", "valid"))
    n = prepared["partitions"]["train"]["pairs"]
    available, _ = memory_state()
    min_ram = int(3.5 * 1024 ** 3) if n >= 20_000_000 else max(128 * 1024 ** 2, n * 14 * 10)
    require(available is not None or n < 20_000_000, "Cannot verify RAM before full training")
    require(available is None or available >= min_ram, f"Insufficient available RAM: {available} < {min_ram}")
    require(shutil.disk_usage(run).free > n * (len(FEATURES) * 4 + 1) + 1024 ** 3,
            "Insufficient disk space for training memmaps")
    out.mkdir(exist_ok=False)
    models, profile = disk_backed_fit(run, n, split["evaluation"]["num_threads"])
    valid = pd.read_parquet(run / "prepared/valid_pairs.parquet", columns=EVAL_COLUMNS)
    report = evaluation_report(valid, models, split, mapping, "valid", out)
    write_json(run / "model_lock.json", {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name, "primary": PRIMARY,
        "evaluation": split["evaluation"], "features": list(FEATURES),
        "prepared_manifest_sha256": sha(run / "prepared_manifest.json"),
        "split_csv_sha256": split["split_csv_sha256"],
        "train_sha256": prepared["partitions"]["train"]["sha256"],
        "valid_sha256": prepared["partitions"]["valid"]["sha256"],
        "train_pairs": n, "validation": report, "test_was_not_opened": True,
        "models": {name: {"path": f"models/{name.lower()}_model.joblib",
                          "sha256": sha(out / f"{name.lower()}_model.joblib")}
                   for name in ("LR14", "LGBM14")},
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "numpy": np.__version__, "pandas": pd.__version__, "pyarrow": pa.__version__,
                        "scikit_learn": sklearn.__version__, "lightgbm": lightgbm_version,
                        "joblib": joblib.__version__},
        "available_ram_before_fit": available, "min_required_ram_bytes": min_ram, "fit_profile": profile,
    })
    print("[PASS] LR14 primary locked after Validation; Test unopened", flush=True)


def frozen_models(run, names):
    lock = read_json(run / "model_lock.json")
    require(lock["status"] == "PASS" and lock["protocol"] == PROTOCOL and lock["run_id"] == run.name,
            "Wrong Original model lock")
    require(lock["primary"] == PRIMARY and lock["features"] == list(FEATURES) and lock["test_was_not_opened"],
            "Model, features or pre-Test lock changed")
    require(lock["prepared_manifest_sha256"] == sha(run / "prepared_manifest.json"), "Prepared manifest differs from lock")
    models = {}
    for name in names:
        entry = lock["models"][name]
        path = run / "models" / f"{name.lower()}_model.joblib"
        require(entry["path"] == path.relative_to(run).as_posix() and sha(path) == entry["sha256"],
                f"{name} artifact does not match lock")
        wrapped = joblib.load(path)
        require(wrapped["features"] == list(FEATURES), "Saved model feature order differs")
        model = wrapped["model"]
        require(model.n_features_in_ == len(FEATURES) and list(model.classes_) == [0, 1], "Invalid saved model schema")
        models[name] = model
    return lock, models


def test(run):
    out = run / "test"
    require(not out.exists(), "Test was already opened for this run")
    split, prepared, mapping = snapshot(run, ())
    lock, models = frozen_models(run, ("LR14", "LGBM14"))
    require(lock["evaluation"] == split["evaluation"] and lock["split_csv_sha256"] == split["split_csv_sha256"],
            "Frozen policy or split changed")
    # Create the one-shot marker before opening the frozen Test Parquet.
    out.mkdir(exist_ok=False)
    snapshot(run, ("test",))
    frame = pd.read_parquet(run / "prepared/test_pairs.parquet", columns=EVAL_COLUMNS)
    scores = evaluation_report(frame, models, split, mapping, "test", out)
    write_json(run / "test_metrics.json", {
        **scores, "status": "PASS", "protocol": PROTOCOL, "run_id": run.name, "primary": PRIMARY,
        "model_lock_sha256": sha(run / "model_lock.json"), "test_sha256": prepared["partitions"]["test"]["sha256"],
        "test_tuning": False,
    })
    print("[PASS] Original Test evaluated once", flush=True)
