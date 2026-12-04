"""Freeze a new publication split and stream five verified Ranges into it."""

from collections import Counter
from pathlib import Path
import csv
import hashlib
import subprocess

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .source_qa import BATCH_SIZE, FEATURES, META, PARTITIONS, RANGES
from .source_qa import assert_schema, read_json, require, sha, verified_file, write_json

PROTOCOL = "M3_ORIGINAL_ARXIV_ONLY_LR14_K5_V1"
SEED = 42
METHODS = ("B1", "B2", "LR14", "LGBM14")
PRIMARY = "LR14"
HOLDOUT_K = 5
BASELINES = {"B1": {"title_levenshtein": 1.0},
             "B2": {"title_levenshtein": 0.7, "author_jaccard": 0.2, "year_exact": 0.1}}
LR_PARAMETERS = {"solver": "lbfgs", "max_iter": 1000, "class_weight": None, "random_state": SEED}
LGBM_PARAMETERS = {
    "boosting_type": "gbdt", "objective": "binary", "n_estimators": 300,
    "learning_rate": 0.05, "num_leaves": 31, "min_child_samples": 100,
    "reg_lambda": 1.0, "class_weight": None, "random_state": SEED,
    "deterministic": True, "force_col_wise": True, "verbosity": -1,
}
SPLIT_FIELDS = ("arxiv_id", "range", "partition", "label_source", "labeled_queries", "past_evaluation")


def code_version():
    root = Path(__file__).resolve().parents[3]
    try:
        result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True)
        head = result.stdout.strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        head = None
    paths = sorted(Path(__file__).resolve().parent.glob("*.py"))
    paths += [root / "src/m3_matching/mrr_metrics.py", root / "src/m3_matching/features.py"]
    return {"git_head": head, "sha256": {p.relative_to(root).as_posix(): sha(p) for p in paths}}


def historical_exposure(paths):
    exposed, prior_test, records = {"2609.39546", "2609.39989"}, set(), []
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                parts = {row["partition"], row.get("old_partition")}
                pid = row["arxiv_id"]
                if parts.intersection({"test", "valid"}):
                    exposed.add(pid)
                if "test" in parts:
                    prior_test.add(pid)
        records.append({"basename": path.name, "sha256": sha(path)})
    return exposed, prior_test, records


def choose_split(publications, exposed, prior_test):
    holders = {"test": [], "valid": []}
    mapping = dict.fromkeys(publications, "train")
    for ran in RANGES:
        for source in ("manual", "auto"):
            candidates = [pid for pid, row in publications.items()
                          if row["range"] == ran and row["source"] == source]
            require(len(candidates) >= 2, f"{ran} requires two {source} holdout publications")
            for partition in ("test", "valid"):
                def priority(pid):
                    key = f"{SEED}/{ran}/{source}/{partition}/{pid}".encode()
                    return (
                        pid in prior_test or publications[pid]["old_partition"] == "test",
                        pid in exposed or publications[pid]["old_partition"] == "valid",
                        hashlib.sha256(key).digest(), pid,
                    )
                selected = min(candidates, key=priority)
                mapping[selected] = partition
                holders[partition].append(selected)
                candidates.remove(selected)
    require(not set(holders["valid"]).intersection(holders["test"]), "Overlapping holdouts")
    return mapping, holders


def partition_counts(publications, mapping):
    counts = {part: Counter() for part in PARTITIONS}
    groups = {}
    for pid, row in publications.items():
        part = mapping[pid]
        group = groups.setdefault((part, row["range"], row["source"]), Counter())
        for bucket in (counts[part], group):
            bucket["publications"] += 1
            for field in ("queries", "pairs", "matching_queries", "gt_null_queries", "outside_pool_queries"):
                bucket[field] += row[field]
    return counts, [{"partition": part, "range": ran, "source": source, **values}
                    for (part, ran, source), values in sorted(groups.items())]


def freeze_split(run, publications, sources, histories, source_audit_sha, num_threads):
    exposed, prior_test, history_records = historical_exposure(histories)
    mapping, holders = choose_split(publications, exposed, prior_test)
    counts, by_group = partition_counts(publications, mapping)
    split = run / "publication_split.csv"
    with split.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, SPLIT_FIELDS)
        writer.writeheader()
        for pid, item in sorted(publications.items()):
            past = ("test" if pid in prior_test or item["old_partition"] == "test" else
                    "validation_or_diagnostic" if pid in exposed or item["old_partition"] == "valid" else "not_found")
            writer.writerow(dict(arxiv_id=pid, range=item["range"], partition=mapping[pid],
                                 label_source=item["source"], labeled_queries=item["queries"], past_evaluation=past))
    manifest = {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name, "holdout_k": HOLDOUT_K,
        "seed": SEED, "split_csv_sha256": sha(split), "source_audit_sha256": source_audit_sha,
        "features": list(FEATURES), "source_pairs": sources,
        "code": code_version(),
        "global_holdouts": holders, "partitions": counts, "groups": by_group,
        "history_ledgers": history_records,
        "test_previous_evaluation": [pid for pid in holders["test"]
                                     if pid in exposed or publications[pid]["old_partition"] != "train"],
        "history_policy": "Prefer never evaluated in supplied V2/V3 ledgers and source partitions; "
                          "fallback avoids prior Test before prior Validation. Lack of evidence is not blindness.",
        "evaluation": {"official_metric": "mrr_at_5", "eligible": "one in-pool positive",
                       "tie_break": "original candidate order", "methods": list(METHODS),
                       "primary": PRIMARY, "primary_policy": "predeclared LR14; no Test tuning",
                       "baselines": BASELINES,
                       "lr_parameters": LR_PARAMETERS, "lgbm_parameters": LGBM_PARAMETERS,
                       "num_threads": num_threads},
    }
    write_json(run / "split_manifest.json", manifest)
    return manifest


def verify_inputs(input_dir, audit_path):
    audit = read_json(audit_path)
    require(audit.get("status") == "PASS" and set(audit["ranges"]) == set(RANGES), "Source QA did not pass")
    metadata = input_dir / "drive_sources.json"
    require(sha(metadata) == audit["source_manifest_sha256"], "Input source manifest changed")
    require(sha(input_dir / "automatic_publications.json") == audit["automatic_provenance_sha256"],
            "Automatic provenance inventory changed")
    records = read_json(metadata)["ranges"]
    paths = {}
    for ran in RANGES:
        record = records[ran]
        folder = input_dir / ("range_" + ran[1:])
        paths[ran] = verified_file(folder / "dataset_pairs.parquet", record["pairs"])
        require(sha(paths[ran]) == audit["ranges"][ran]["pairs_sha256"], f"{ran}: source differs from QA")
        verified_file(folder / "dataset_report.json", record["report"])
        verified_file(folder / "references.json", record["reference"])
    return paths, audit


def write_partitioned(run, paths, manifest):
    prepared = run / "prepared"
    prepared.mkdir(exist_ok=False)
    paths_out = {p: prepared / f"{p}_pairs.parquet" for p in PARTITIONS}
    columns = list(META + FEATURES)
    sizes = Counter()
    writers = {}
    try:
        for ran, path in paths.items():
            pf = pq.ParquetFile(path)
            assert_schema(pf)
            masks = {p: pa.array([pid for pid in manifest["global_holdouts"][p]], type=pa.string())
                     for p in ("valid", "test")}
            for batch in pf.iter_batches(batch_size=BATCH_SIZE, columns=columns):
                table = pa.Table.from_batches([batch]).replace_schema_metadata(None)
                ids = table["arxiv_id"]
                val, test = (pc.is_in(ids, value_set=masks[p]) for p in ("valid", "test"))
                for part, mask in zip(PARTITIONS, (pc.invert(pc.or_(val, test)), val, test)):
                    chunk = table.filter(mask)
                    if not chunk.num_rows:
                        continue
                    i = chunk.schema.get_field_index("partition")
                    chunk = chunk.set_column(i, "partition", pa.array([part] * chunk.num_rows, type=pa.string()))
                    if part not in writers:
                        writers[part] = pq.ParquetWriter(paths_out[part], chunk.schema, compression="zstd")
                    writers[part].write_table(chunk)
                    sizes[part] += chunk.num_rows
            require(sha(path) == manifest["source_pairs"][ran]["sha256"], f"{ran}: source changed during Prepare")
            print(f"[PREPARE] {ran} complete", flush=True)
    finally:
        for writer in writers.values():
            writer.close()
    require(all(sizes[p] == manifest["partitions"][p]["pairs"] for p in PARTITIONS), "Prepared pair counts differ")
    write_json(run / "prepared_manifest.json", {
        "status": "PASS", "protocol": PROTOCOL, "split_manifest_sha256": sha(run / "split_manifest.json"),
        "split_csv_sha256": manifest["split_csv_sha256"], "features": list(FEATURES),
        "partitions": {p: {**manifest["partitions"][p], "path": paths_out[p].relative_to(run).as_posix(),
                           "sha256": sha(paths_out[p])} for p in PARTITIONS},
    })


def prepare(input_dir, audit_path, run, histories, num_threads):
    require(not run.exists(), f"Run already exists: {run}")
    require(not run.resolve().is_relative_to(input_dir.resolve()), "Output cannot be inside the source input")
    require(histories, "At least one historical split CSV is required")
    paths, audit = verify_inputs(input_dir, audit_path)
    run.mkdir(parents=True, exist_ok=False)
    publications = audit["publications"]
    hashes = {r: {"sha256": audit["ranges"][r]["pairs_sha256"], "size_bytes": paths[r].stat().st_size,
                  "path": paths[r].relative_to(input_dir).as_posix()} for r in RANGES}
    manifest = freeze_split(run, publications, hashes, histories, sha(audit_path), num_threads)
    write_partitioned(run, paths, manifest)
    print("[PASS] Frozen Original split and Prepare", flush=True)
