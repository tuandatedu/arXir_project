"""Export experimental Predictions and verify the unchanged source and mask."""

from collections import Counter
from itertools import chain

import pyarrow as pa
import pyarrow.parquet as pq

from src.m3_matching.ml_original.outputs import (
    CANDS, SCHEMA, checked_csv, keys_from_train, read_rankings, stored_predictions,
    train_predictions, verify_columns, verify_holdout,
)
from src.m3_matching.ml_original.prepare import METHODS, PRIMARY
from src.m3_matching.ml_original.source_qa import (
    BATCH_SIZE, PARTITIONS, read_json, reference_pools, require, sha, write_json,
)

from .model import locked_models, mask_breakdown, snapshot
from .preflight import RANGES, baseline_lock, metadata_paths
from .prepare import PROTOCOL, partition_paths, transform_partition


def completed_test(run, manifest):
    test = read_json(run / "test_metrics.json")
    require(test["status"] == "PASS" and test["protocol"] == PROTOCOL and test["run_id"] == run.name
            and test["primary"] == PRIMARY and not test["test_tuning"]
            and test["model_lock_sha256"] == sha(run / "model_lock.json")
            and test["test_sha256"] == manifest["partitions"]["test"]["pairs_sha256"],
            "Missing or invalid masked Test result")
    checked_csv(run / "test", "test", test)
    return test


def export(run):
    out = run / "predictions"
    require(not out.exists() and not (run / "predictions_manifest.json").exists(),
            "Refusing to overwrite masking Predictions")
    manifest, mapping = snapshot(run, ("train",))
    lock, models = locked_models(run, manifest, (PRIMARY,))
    test = completed_test(run, manifest)
    out.mkdir(exist_ok=False)
    path = out / "predictions.parquet"
    streams = (
        train_predictions(run / "prepared/train_pairs.parquet", models[PRIMARY]),
        stored_predictions(run / "models", "valid", lock["validation"]),
        stored_predictions(run / "test", "test", test),
    )
    counts, pending = Counter(), []
    with pq.ParquetWriter(path, SCHEMA, compression="zstd") as writer:
        for part, stream in zip(PARTITIONS, streams):
            for row in stream:
                publication = mapping[row["arxiv_id"]]
                require(row["partition"] == publication["partition"] == part, "Prediction partition mismatch")
                counts[part] += 1
                pending.append(row)
                if len(pending) == BATCH_SIZE:
                    writer.write_table(pa.Table.from_pylist(pending, schema=SCHEMA))
                    pending.clear()
            require(counts[part] == manifest["partitions"][part]["queries"], f"Incorrect {part} Predictions count")
            print(f"[EXPORT] {part}: {counts[part]:,} queries", flush=True)
        if pending:
            writer.write_table(pa.Table.from_pylist(pending, schema=SCHEMA))
    write_json(run / "predictions_manifest.json", {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name, "primary": PRIMARY, "research_only": True,
        "columns": SCHEMA.names, "model_lock_sha256": sha(run / "model_lock.json"),
        "test_metrics_sha256": sha(run / "test_metrics.json"),
        "file": {"path": path.relative_to(run).as_posix(), "bytes": path.stat().st_size,
                 "rows": sum(counts.values()), "sha256": sha(path)},
        "counts": counts,
    })


def comparison(run, baseline_run, lock, test):
    orig_lock = read_json(baseline_run / "model_lock.json")
    orig_test = read_json(baseline_run / "test_metrics.json")
    result = {}
    for part, original, masked in (("valid", orig_lock["validation"], lock["validation"]),
                                   ("test", orig_test, test)):
        folder = "models" if part == "valid" else "test"
        checked_csv(baseline_run / folder, part, original)
        orig_queries, _ = read_rankings(baseline_run / folder, part)
        groups_p1 = mask_breakdown(run, part, orig_queries)
        groups_p2 = masked["by_mask"]
        p1_sources, p2_sources = original["per_source_publication"], masked["per_source_publication"]
        methods = {}
        for method in METHODS:
            def entry(original_stats, masked_stats, original_count, masked_count):
                require(original_count == masked_count, f"{part}: eligible count differs between experiments")
                return {"original": original_stats, "masking": masked_stats,
                        "delta": None if original_stats is None or masked_stats is None else masked_stats - original_stats,
                        "matching_queries": masked_count}

            p1, p2 = original["by_method"][method], masked["by_method"][method]
            scopes = {
                "all": entry(p1["mrr_at_5"], p2["mrr_at_5"], p1["matching_queries"], p2["matching_queries"]),
                "publication_macro": entry(original["publication_macro_mrr_at_5"][method],
                                           masked["publication_macro_mrr_at_5"][method],
                                           p1["matching_queries"], p2["matching_queries"]),
            }
            for source in ("manual", "auto"):
                first, second = p1_sources[source], p2_sources[source]
                scopes[source] = entry(first["mrr_at_5"][method], second["mrr_at_5"][method],
                                       first["matching_queries"], second["matching_queries"])
            for group, original_mask in groups_p1.items():
                first, second = original_mask[method], groups_p2[group][method]
                scopes[group] = entry(first["mrr_at_5"], second["mrr_at_5"],
                                      first["matching_queries"], second["matching_queries"])
            methods[method] = scopes
        result[part] = methods
    return result


def audit(run, baseline_run, input_dir, metadata_dir):
    out = run / "audit.json"
    comp = run / "comparison_pipeline1.json"
    require(not out.exists() and not comp.exists(), "Refusing to overwrite masking Audit or comparison")
    manifest, mapping = snapshot(run, PARTITIONS)
    lock, _ = locked_models(run, manifest)
    test = completed_test(run, manifest)
    require(sha(baseline_run / "split_manifest.json") == manifest["baseline_manifest_sha256"], "Original split changed")
    _, original_mapping = baseline_lock(baseline_run, manifest["split_sha256"])
    require(mapping == original_mapping, "Masked split differs from Original")
    report = read_json(run / "predictions_manifest.json")
    require(report["status"] == "PASS" and report["protocol"] == PROTOCOL and report["run_id"] == run.name
            and report["research_only"] and report["columns"] == SCHEMA.names and report["primary"] == PRIMARY
            and report["model_lock_sha256"] == sha(run / "model_lock.json")
            and report["test_metrics_sha256"] == sha(run / "test_metrics.json"), "Incorrect Predictions lock")
    drive, metadata = input_dir / "drive_sources.json", metadata_dir / "drive_metadata.json"
    qa = read_json(run / "source_audit.json")
    require(sha(drive) == qa["source_manifest_sha256"] and sha(metadata) == qa["metadata_manifest_sha256"],
            "Source or metadata inventories changed after Prepare")
    records, meta = read_json(drive)["ranges"], read_json(metadata)["ranges"]
    refs = {}
    for ran in RANGES:
        paths = metadata_paths(input_dir, metadata_dir, records, meta, ran)
        require({name: sha(path) for name, path in paths.items()} == manifest["sources"][ran],
                f"{ran}: verified inputs changed")
        refs.update(reference_pools(paths["references.json"]))
    for part in PARTITIONS:
        source, info = partition_paths(baseline_run, part)
        stats = transform_partition(source, part, mapping, run / "prepared" / f"{part}_pairs.parquet",
                                    run / "prepared" / f"{part}_mask_queries.parquet")
        saved = manifest["partitions"][part]
        require(all(saved[key] == value for key, value in stats.items())
                and saved["original_sha256"] == info["sha256"], "Mask audit differs from frozen totals")
        print(f"[AUDIT] {part}: IDs, labels, order and mask verified", flush=True)
    split = {"global_holdouts": {part: [pid for pid, row in mapping.items() if row["partition"] == part]
                                 for part in ("valid", "test")}}
    holdouts = {}
    for part, stats in (("valid", lock["validation"]), ("test", test)):
        holdouts[part] = verify_holdout(run, part, split, mapping, stats)
        folder = "models" if part == "valid" else "test"
        queries, _ = read_rankings(run / folder, part)
        require(mask_breakdown(run, part, queries) == stats["by_mask"], "Official mask metrics differ from the CSV")
    expected_train = keys_from_train(run / "prepared/train_pairs.parquet")
    prediction_file = run / "predictions/predictions.parquet"
    require(report["file"]["path"] == prediction_file.relative_to(run).as_posix(), "Invalid prediction path")
    parquet = verify_columns(prediction_file, report["file"])
    counts = Counter()
    for row in chain.from_iterable(batch.to_pylist() for batch in parquet.iter_batches(batch_size=BATCH_SIZE)):
        pid, key, gt, part = (row[name] for name in ("arxiv_id", "citation_key", "groundtruth_arxiv_id", "partition"))
        require(mapping[pid]["partition"] == part, "Prediction outside assigned partition")
        if part == "train":
            require((pid, key) in expected_train and expected_train.pop((pid, key)) == gt,
                    "Invalid or duplicate Train query")
        else:
            require(holdouts[part].pop((pid, key), None) == row, "Holdout prediction differs from locked Test/Valid")
        cands = [row[name] for name in CANDS]
        nonnull = [ref for ref in cands if ref is not None]
        require(nonnull and len(nonnull) == len(set(nonnull))
                and nonnull + [None] * (5 - len(nonnull)) == cands
                and all(ref in refs.get(pid, ()) for ref in nonnull), "Invalid or foreign candidate")
        counts[part] += 1
    require(not expected_train and not any(holdouts.values()) and counts == report["counts"],
            "Predictions query counts differ")
    comparison_result = comparison(run, baseline_run, lock, test)
    write_json(comp, {"status": "PASS", "original_model_lock_sha256": sha(baseline_run / "model_lock.json"),
                      "original_test_sha256": sha(baseline_run / "test_metrics.json"),
                      "scope": "MRR@5 differences on the same eligible queries and split", "metrics": comparison_result})
    write_json(out, {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name, "counts": counts,
        "predictions_manifest_sha256": sha(run / "predictions_manifest.json"), "comparison_sha256": sha(comp),
        "checks": ["source, model, split and output SHA-256", "full pair identity and masking replay",
                   "query-level mask consistency", "same-publication arXiv candidate pool",
                   "experimental Prediction schema, coverage and padding", "official MRR from saved CSV"],
    })
    print("[PASS] Masking audit, experimental Predictions, Original comparison", flush=True)
