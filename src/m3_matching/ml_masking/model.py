"""Train and score the frozen masking protocol with the Original estimators."""

import platform
import shutil
from importlib.metadata import version

import joblib
import pandas as pd
import pyarrow.parquet as pq

from src.m3_matching.ml_original.model import EVAL_COLUMNS, disk_backed_fit, evaluation_report, memory_state
from src.m3_matching.ml_original.outputs import checked_csv, read_rankings
from src.m3_matching.ml_original.prepare import BASELINES, HOLDOUT_K, LGBM_PARAMETERS, LR_PARAMETERS, METHODS, PRIMARY
from src.m3_matching.ml_original.source_qa import FEATURES, read_json, require, sha, write_json
from src.m3_matching.mrr_metrics import summarize_methods

from .masking import SPLIT_SHA, verify_policy
from .preflight import load_split
from .prepare import PROTOCOL, code_hashes


def snapshot(run, parts):
    manifest = read_json(run / "masking_manifest.json")
    require(manifest["status"] == "PASS" and manifest["protocol"] == PROTOCOL
            and manifest["run_id"] == run.name and manifest["features"] == list(FEATURES),
            "Invalid masking run")
    require(manifest["fixture"] == (manifest["split_sha256"] != SPLIT_SHA), "Invalid fixture declaration")
    require(manifest["code"] == code_hashes(), "Frozen masking code differs")
    require(sha(run / "source_audit.json") == manifest["source_audit_sha256"], "Source QA changed")
    require(sha(run / "masking_policy.json") == manifest["policy_sha256"], "Mask policy changed")
    verify_policy(run / "masking_policy.json")
    mapping = load_split(run / "publication_split.csv", manifest["split_sha256"])
    policy = manifest["frozen_evaluation"]
    require(policy["methods"] == list(METHODS) and policy["primary"] == PRIMARY
            and policy["lr_parameters"] == LR_PARAMETERS and policy["lgbm_parameters"] == LGBM_PARAMETERS
            and policy["baselines"] == BASELINES and policy["official_metric"] == "mrr_at_5",
            "Evaluation differs from the fixed Original protocol")
    for part in parts:
        info = manifest["partitions"][part]
        require(sha(run / "prepared" / f"{part}_pairs.parquet") == info["pairs_sha256"]
                and sha(run / "prepared" / f"{part}_mask_queries.parquet") == info["queries_sha256"],
                f"Masked {part} data changed")
        require(not manifest["fixture"] or info["pairs"] <= 100_000, "Oversized synthetic fixture")
    return manifest, mapping


def mask_breakdown(run, part, records):
    ledger = pq.read_table(run / "prepared" / f"{part}_mask_queries.parquet").to_pylist()
    keys = {(row["arxiv_id"], row["citation_key"]): row for row in ledger}
    require(len(keys) == len(ledger) and set(keys) == set(records), "Holdout and mask ledger differ")
    groups = {key: [] for key in ("selected", "unselected", "changed", "selected_but_no_effect")}
    for key, result in records.items():
        mask = keys[key]
        require(mask["positive"] == result["positive"]
                and mask["groundtruth_arxiv_id"] == result["groundtruth_arxiv_id"], "Holdout label mismatch")
        groups["selected" if mask["mask_group"] else "unselected"].append(result)
        if mask["mask_group"]:
            group = "changed" if mask["feature_changed"] else "selected_but_no_effect"
            groups[group].append(result)
    return {name: {method: {**values, "rr_zero_queries": sum(row[f"{method}_rr_at_5"] == 0 for row in rows)}
                   for method, values in summarize_methods(rows, METHODS).items()}
            for name, rows in groups.items()}


def evaluate(run, part, models, mapping, out):
    frame = pd.read_parquet(run / "prepared" / f"{part}_pairs.parquet", columns=EVAL_COLUMNS)
    split = {"global_holdouts": {part: [pid for pid, row in mapping.items() if row["partition"] == part]}}
    report = evaluation_report(frame, models, split, mapping, part, out)
    records, _ = read_rankings(out, part)
    report["by_mask"] = mask_breakdown(run, part, records)
    return report


def train(run):
    out = run / "models"
    require(not out.exists() and not (run / "model_lock.json").exists(), "Refusing to overwrite masked models")
    manifest, mapping = snapshot(run, ("train", "valid"))
    rows = manifest["partitions"]["train"]["pairs"]
    available, _ = memory_state()
    threshold = int(3.5 * 1024**3) if rows >= 20_000_000 else max(128 * 1024**2, rows * len(FEATURES) * 10)
    require(available is not None or rows < 20_000_000, "Cannot verify RAM before training")
    require(available is None or available >= threshold, f"Available RAM below threshold: {available} < {threshold}")
    require(shutil.disk_usage(run).free > rows * (len(FEATURES) * 4 + 1) + 1024**3, "Insufficient memmap disk space")
    out.mkdir(exist_ok=False)
    models, profile = disk_backed_fit(run, rows, manifest["frozen_evaluation"]["num_threads"])
    valid = evaluate(run, "valid", models, mapping, out)
    write_json(run / "model_lock.json", {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name,
        "fixture": manifest["fixture"], "primary": PRIMARY, "features": list(FEATURES),
        "manifest_sha256": sha(run / "masking_manifest.json"), "policy_sha256": manifest["policy_sha256"],
        "split_sha256": manifest["split_sha256"], "evaluation": manifest["frozen_evaluation"],
        "validation": valid, "test_was_not_opened": True,
        "models": {name: {"path": f"models/{name.lower()}_model.joblib",
                          "sha256": sha(out / f"{name.lower()}_model.joblib")}
                   for name in (PRIMARY, "LGBM14")},
        "fit_profile": profile, "available_ram_before_fit": available, "train_pairs": rows,
        "environment": {"python": platform.python_version(), **{
            dependency: version(dependency) for dependency in
            ("numpy", "pandas", "pyarrow", "scikit-learn", "lightgbm", "joblib", "rapidfuzz", "threadpoolctl")}},
    })
    print("[PASS] Masked models and Validation locked; Test not opened", flush=True)


def locked_models(run, manifest, names=METHODS[2:]):
    lock = read_json(run / "model_lock.json")
    require(lock["status"] == "PASS" and lock["protocol"] == PROTOCOL
            and lock["run_id"] == run.name and lock["fixture"] == manifest["fixture"]
            and lock["features"] == list(FEATURES) and lock["primary"] == PRIMARY
            and lock["test_was_not_opened"] and lock["evaluation"] == manifest["frozen_evaluation"]
            and lock["policy_sha256"] == manifest["policy_sha256"]
            and lock["split_sha256"] == manifest["split_sha256"]
            and lock["manifest_sha256"] == sha(run / "masking_manifest.json"), "Invalid pre-Test model lock")
    checked_csv(run / "models", "valid", lock["validation"])
    models = {}
    for name in names:
        meta = lock["models"][name]
        path = run / "models" / f"{name.lower()}_model.joblib"
        require(meta["path"] == path.relative_to(run).as_posix()
                and sha(path) == meta["sha256"], f"Model {name} checksum mismatch")
        wrapper = joblib.load(path)
        model = wrapper["model"]
        require(wrapper["features"] == list(FEATURES) and model.n_features_in_ == len(FEATURES)
                and list(model.classes_) == [0, 1], f"Invalid {name} model schema")
        models[name] = model
    return lock, models


def test(run):
    out = run / "test"
    require(not out.exists() and not (run / "test_metrics.json").exists(), "Masked Test was already opened")
    manifest, mapping = snapshot(run, ())
    _, models = locked_models(run, manifest)
    out.mkdir(exist_ok=False)
    snapshot(run, ("test",))
    report = evaluate(run, "test", models, mapping, out)
    write_json(run / "test_metrics.json", {
        **report, "status": "PASS", "protocol": PROTOCOL, "run_id": run.name,
        "primary": PRIMARY, "test_tuning": False, "model_lock_sha256": sha(run / "model_lock.json"),
        "test_sha256": manifest["partitions"]["test"]["pairs_sha256"],
    })
    print("[PASS] Masked Test evaluated once", flush=True)
