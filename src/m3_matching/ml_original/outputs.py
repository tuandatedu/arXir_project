"""Export frozen LR14 rankings and verify their coverage and official metrics."""

from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
import hashlib
import json
from math import isfinite

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from src.common.ids import normalize_arxiv_id
from src.m3_matching.mrr_metrics import query_columns, rr_at_5, summarize_holdouts, summarize_methods

from .model import frozen_models, snapshot
from .prepare import HOLDOUT_K, METHODS, PRIMARY, PROTOCOL
from .source_qa import BATCH_SIZE, FEATURES, PARTITIONS, RANGES
from .source_qa import read_json, reference_pools, require, sha, verified_file, write_json

CANDS = tuple(f"cand_{i}" for i in range(1, 6))
SCHEMA = pa.schema([
    pa.field("arxiv_id", pa.string(), nullable=False),
    pa.field("partition", pa.dictionary(pa.int8(), pa.string()), nullable=False),
    pa.field("citation_key", pa.string(), nullable=False),
    pa.field("groundtruth_arxiv_id", pa.string()),
    *(pa.field(name, pa.string()) for name in CANDS),
])
QUERY_FIELDS = ("arxiv_id", "citation_key", "groundtruth_arxiv_id")


def read_rankings(folder, part):
    rows = {}
    with (folder / f"{part}_query_metrics.csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames == list(query_columns(METHODS)), f"Incorrect {part} query CSV schema")
        for item in reader:
            pid, key, gt = (item[k] for k in QUERY_FIELDS)
            gt = gt or None
            query = pid, key
            positive, outside = int(item["positive"]), int(item["known_gt_outside_pool"])
            require(pid and key and query not in rows, f"Missing or duplicate {part} query")
            require(positive in (0, 1) and (not positive or gt)
                    and outside == int(gt is not None and not positive), f"Invalid {part} eligibility")
            row = dict(arxiv_id=pid, citation_key=key, groundtruth_arxiv_id=gt,
                       positive=positive, known_gt_outside_pool=outside)
            for method in METHODS:
                rank_field, rr_field = f"{method}_rank", f"{method}_rr_at_5"
                rank = int(item[rank_field]) if item[rank_field] else None
                rr = float(item[rr_field]) if item[rr_field] else None
                require((rank is not None) == bool(positive) and (rank is None or rank > 0),
                        f"Invalid {part} matching rank")
                require(rr == rr_at_5(rank), f"Invalid {part} reciprocal rank")
                row[rank_field], row[rr_field] = rank, rr
            rows[query] = row

    rankings = defaultdict(list)
    with (folder / f"{part}_top5.csv").open(encoding="utf-8", newline="") as stream:
        for item in csv.DictReader(stream):
            query, method = (item["arxiv_id"], item["citation_key"]), item["method"]
            require(query in rows and method in METHODS, f"Unexpected {part} ranking key")
            values = rankings[method, query]
            ref, rank, score = item["ref_arxiv_id"], int(item["rank"]), float(item["score"])
            require(len(values) + 1 == rank <= 5 and isfinite(score)
                    and (not values or score <= values[-1][1]), f"Invalid {part} top-five order")
            require(ref and all(ref != earlier for earlier, _ in values), f"Duplicate {part} candidate")
            expected_rank = rows[query][f"{method}_rank"]
            hits = rows[query]["groundtruth_arxiv_id"] == ref
            require(int(item["label"]) == int(hits) == int(expected_rank == rank),
                    f"Incorrect {part} Top-5 match")
            values.append((ref, score))
    for query, row in rows.items():
        for method in METHODS:
            ranked = rankings[method, query]
            rank = row[f"{method}_rank"]
            require(ranked and (rank is None or rank > 5 or rank <= len(ranked)), f"Incomplete {part} Top-5")
    return rows, rankings


def prediction(key, gt, part, refs):
    values = [*refs, *([None] * (5 - len(refs)))]
    return {"arxiv_id": key[0], "partition": part, "citation_key": key[1],
            "groundtruth_arxiv_id": gt, **dict(zip(CANDS, values))}


def checked_csv(folder, part, report):
    expected = {f"{part}_query_metrics.csv", f"{part}_top5.csv"}
    require(set(report["csv_sha256"]) == expected, f"Invalid locked {part} CSV manifest")
    for name in expected:
        require(sha(folder / name) == report["csv_sha256"][name], f"Changed {part} ranking or metrics CSV")


def stored_predictions(folder, part, report):
    checked_csv(folder, part, report)
    rows, rankings = read_rankings(folder, part)
    for key, row in rows.items():
        yield prediction(key, row["groundtruth_arxiv_id"], part, [ref for ref, _ in rankings[PRIMARY, key]])


def train_predictions(path, model):
    query, gt, candidates = None, None, []
    columns = [*QUERY_FIELDS, "ref_arxiv_id", *FEATURES]
    pf = pq.ParquetFile(path)
    for batch in pf.iter_batches(batch_size=BATCH_SIZE, columns=columns):
        matrix = np.column_stack([batch.column(name).to_numpy() for name in FEATURES])
        require(np.isfinite(matrix).all(), "Invalid Train inference features")
        scores = model.predict_proba(matrix)[:, 1]
        require(np.isfinite(scores).all(), "Invalid Train inference scores")
        keys = [batch.column(name).to_pylist() for name in columns[:4]]
        for pid, citation, observed_gt, ref, score in zip(*keys, scores):
            if (pid, citation) != query:
                if query is not None:
                    refs = [ref for _, ref in sorted(candidates, key=lambda entry: -entry[0])[:5]]
                    yield prediction(query, gt, "train", refs)
                query, gt, candidates = (pid, citation), observed_gt, []
            candidates.append((score, ref))
    if query is not None:
        refs = [ref for _, ref in sorted(candidates, key=lambda entry: -entry[0])[:5]]
        yield prediction(query, gt, "train", refs)


def export(run):
    out = run / "predictions"
    require(not out.exists(), "Refusing to overwrite Original predictions")
    _, prepared, mapping = snapshot(run, ("train",))
    lock, models = frozen_models(run, (PRIMARY,))
    test_path = run / "test_metrics.json"
    test = read_json(test_path)
    require(test["status"] == "PASS" and test["model_lock_sha256"] == sha(run / "model_lock.json"),
            "Export requires the completed locked Test")
    streams = (
        train_predictions(run / "prepared/train_pairs.parquet", models[PRIMARY]),
        stored_predictions(run / "models", "valid", lock["validation"]),
        stored_predictions(run / "test", "test", test),
    )
    out.mkdir(exist_ok=False)
    paths = {"all": out / "predictions.parquet",
             **{ran: out / f"range_{ran[1:]}.parquet" for ran in RANGES}}
    counts, buffers = Counter(), defaultdict(list)
    with ExitStack() as stack:
        writers = {name: stack.enter_context(pq.ParquetWriter(path, SCHEMA, compression="zstd"))
                   for name, path in paths.items()}

        def write_rows(name):
            rows = buffers[name]
            if rows:
                writers[name].write_table(pa.Table.from_pylist(rows, schema=SCHEMA))
                rows.clear()

        for part, stream in zip(PARTITIONS, streams):
            for row in stream:
                publication = mapping[row["arxiv_id"]]
                require(row["partition"] == publication["partition"] == part, "Prediction partition mismatch")
                ran = publication["range"]
                counts[part, ran] += 1
                for name in ("all", ran):
                    buffers[name].append(row)
                    if len(buffers[name]) == BATCH_SIZE:
                        write_rows(name)
            require(sum(counts[part, ran] for ran in RANGES) == prepared["partitions"][part]["queries"],
                    f"Incorrect {part} Predictions count")
            print(f"[EXPORT] {part} complete", flush=True)
        for name in paths:
            write_rows(name)
    write_json(run / "predictions_manifest.json", {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name, "primary": PRIMARY,
        "columns": SCHEMA.names, "scope": "Every query with candidate pairs; no inference for queries omitted upstream",
        "model_lock_sha256": sha(run / "model_lock.json"), "test_metrics_sha256": sha(test_path),
        "split_manifest_sha256": sha(run / "split_manifest.json"),
        "files": {name: {"path": path.relative_to(run).as_posix(), "sha256": sha(path),
                         "bytes": path.stat().st_size, "rows": pq.ParquetFile(path).metadata.num_rows}
                  for name, path in paths.items()},
        "counts": {part: {ran: counts[part, ran] for ran in RANGES} for part in PARTITIONS},
    })


def verify_holdout(run, part, split, mapping, report):
    folder = run / ("models" if part == "valid" else "test")
    checked_csv(folder, part, report)
    records, rankings = read_rankings(folder, part)
    rows = list(records.values())
    groups, macro = summarize_holdouts(rows, METHODS, split["global_holdouts"][part], mapping, HOLDOUT_K)
    misses = {m: sum(row["positive"] == 1 and row[f"{m}_rank"] > 5 for row in rows) for m in METHODS}
    disagreement = sum(len({rankings[m, key][0][0] for m in METHODS}) > 1 for key in records)
    require(report["by_method"] == summarize_methods(rows, METHODS)
            and report["per_source_publication"] == groups and report["publication_macro_mrr_at_5"] == macro
            and report["top5_misses_on_matching_queries"] == misses
            and report["top1_disagreement_queries"] == disagreement, f"Official {part} metrics failed verification")
    return {k: prediction(k, row["groundtruth_arxiv_id"], part, [ref for ref, _ in rankings[PRIMARY, k]])
            for k, row in records.items()}


def verify_columns(path, metadata):
    verified_file(path, {**metadata, "size_bytes": metadata["bytes"]})
    pf = pq.ParquetFile(path)
    require(pf.schema_arrow.equals(SCHEMA) and pf.metadata.num_rows == metadata["rows"],
            f"Prediction schema or row count differs: {path}")
    return pf


def digest_row(digest, row):
    digest.update(json.dumps(list(row.values()), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    digest.update(b"\n")


def keys_from_train(path):
    expected = {}
    current = None
    for batch in pq.ParquetFile(path).iter_batches(batch_size=BATCH_SIZE, columns=QUERY_FIELDS):
        for pid, key, gt in zip(*(batch.column(name).to_pylist() for name in QUERY_FIELDS)):
            query = pid, key
            if query != current:
                require(query not in expected, "Repeated Train query in prepared snapshot")
                expected[query] = gt
                current = query
    return expected


def audit(run, input_dir):
    out = run / "audit.json"
    require(not out.exists(), "Refusing to overwrite Original audit")
    split, prepared, mapping = snapshot(run, ("train", "valid"))
    lock, _ = frozen_models(run, METHODS[2:])
    test_path = run / "test_metrics.json"
    test = read_json(test_path)
    require(test["status"] == "PASS" and not test["test_tuning"] and test["primary"] == PRIMARY
            and test["model_lock_sha256"] == sha(run / "model_lock.json")
            and test["test_sha256"] == prepared["partitions"]["test"]["sha256"]
            == sha(run / "prepared/test_pairs.parquet"), "Test lock verification failed")
    manifest = read_json(run / "predictions_manifest.json")
    require(manifest["status"] == "PASS" and manifest["protocol"] == PROTOCOL and manifest["primary"] == PRIMARY
            and manifest["columns"] == SCHEMA.names
            and manifest["model_lock_sha256"] == sha(run / "model_lock.json")
            and manifest["test_metrics_sha256"] == sha(test_path)
            and manifest["split_manifest_sha256"] == sha(run / "split_manifest.json"), "Prediction lock mismatch")

    expected_holdout = {"valid": verify_holdout(run, "valid", split, mapping, lock["validation"]),
                        "test": verify_holdout(run, "test", split, mapping, test)}
    source = read_json(input_dir / "drive_sources.json")["ranges"]
    refs = {}
    for ran in RANGES:
        folder = input_dir / f"range_{ran[1:]}"
        verified_file(folder / "dataset_pairs.parquet", split["source_pairs"][ran])
        refs.update(reference_pools(verified_file(folder / "references.json", source[ran]["reference"])))
    expected_train = keys_from_train(run / "prepared/train_pairs.parquet")
    digests, counts, by_pub = {ran: hashlib.sha256() for ran in RANGES}, Counter(), Counter()
    prediction_file = run / "predictions/predictions.parquet"
    parquet = verify_columns(prediction_file, manifest["files"]["all"])
    for batch in parquet.iter_batches(batch_size=BATCH_SIZE):
        for row in batch.to_pylist():
            pid, key, gt = (row[name] for name in QUERY_FIELDS)
            partition = row["partition"]
            publication = mapping[pid]
            require(key and publication["partition"] == partition, "Invalid prediction query or partition")
            if partition == "train":
                require((pid, key) in expected_train and expected_train.pop((pid, key)) == gt,
                        "Unexpected, duplicate or inconsistent Train prediction key")
            else:
                require(row == expected_holdout[partition].pop((pid, key), None),
                        "Holdout prediction does not match frozen evaluation")
            candidates = [row[name] for name in CANDS]
            actual = [ref for ref in candidates if ref is not None]
            require(actual and len(actual) == len(set(actual))
                    and candidates == actual + [None] * (5 - len(actual)), "Invalid prediction null padding")
            require(all(ref in refs.get(pid, ()) for ref in actual), "Foreign or non-arXiv prediction candidate")
            require(gt is None or gt == normalize_arxiv_id(gt), "Noncanonical ground truth ID")
            ran = publication["range"]
            counts[partition, ran] += 1
            by_pub[pid] += 1
            digest_row(digests[ran], row)
    require(not expected_train and not any(expected_holdout.values()), "Missing prediction queries")
    require(by_pub == Counter({pid: int(item["labeled_queries"]) for pid, item in mapping.items()}),
            "Prediction publication coverage differs from split")
    require({part: {ran: counts[part, ran] for ran in RANGES} for part in PARTITIONS} == manifest["counts"],
            "Prediction range/partition totals differ from manifest")
    for ran in RANGES:
        pq_range = verify_columns(run / f"predictions/range_{ran[1:]}.parquet", manifest["files"][ran])
        digest = hashlib.sha256()
        for batch in pq_range.iter_batches(batch_size=BATCH_SIZE):
            for row in batch.to_pylist():
                digest_row(digest, row)
        require(digest.hexdigest() == digests[ran].hexdigest(), f"{ran} differs from global predictions")
    write_json(out, {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name,
        "predictions_manifest_sha256": sha(run / "predictions_manifest.json"),
        "rows": sum(counts.values()), "counts": manifest["counts"],
        "scope": "Exactly one prediction per verified candidate-pair query",
        "checks": ["input and frozen artifact hashes", "official MRR@5 from Validation and Test CSV",
                   "all query keys and ground truth", "no duplicate keys or candidates", "same-publication arXiv pool",
                   "order and null padding", "per-Range files equal global slice"],
    })
    print("[PASS] Independent official metrics and Predictions audit", flush=True)
