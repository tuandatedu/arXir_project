"""Stream the frozen Original partitions into masked pairs and a query ledger."""

from collections import Counter
from pathlib import Path
import shutil

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from src.m3_matching.ml_original.source_qa import (
    BATCH_SIZE, FEATURES, META, PARTITIONS, assert_schema, read_json, require, sha, write_json,
)

from .masking import GROUPS, MISSING, SPLIT_SHA, assignment, verify_policy
from .preflight import RANGES, baseline_lock, metadata_paths

PROTOCOL = "M3_MASKING_ARXIV_ONLY_LR14_K5_V1"
QUERY_SCHEMA = pa.schema([
    ("arxiv_id", pa.string()), ("citation_key", pa.string()), ("mask_group", pa.string()),
    ("feature_changed", pa.bool_()), ("groundtruth_arxiv_id", pa.string()), ("positive", pa.int8()),
])


def code_hashes():
    root = Path(__file__).resolve().parents[3]
    folder = Path(__file__).resolve().parent
    paths = [*folder.glob("*.py"), *(folder.parent / "ml_original").glob("*.py"),
             folder.parent / "features.py", folder.parent / "cleaning.py",
             folder.parent / "mrr_metrics.py", folder.parent / "references_io.py",
             root / "src/common/ids.py"]
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(paths)}


def partition_paths(baseline_run, part):
    info = read_json(baseline_run / "prepared_manifest.json")["partitions"][part]
    path = baseline_run / "prepared" / f"{part}_pairs.parquet"
    require(sha(path) == info["sha256"], f"Original {part} checksum mismatch")
    return path, info


def masked_batch(batch, groups):
    result, changed = batch, np.zeros(batch.num_rows, dtype=bool)
    for group_id, group in enumerate(GROUPS, 1):
        selected = groups == group_id
        if selected.any():
            for name, sentinel in MISSING[group].items():
                i = result.schema.get_field_index(name)
                original = batch.column(i).to_numpy()
                updated = np.where(selected, sentinel, original)
                changed |= updated != original
                result = result.set_column(i, batch.schema.field(i), pa.array(updated, type=batch.column(i).type))
    return result, changed


def block_keys(batch):
    ids, keys = (batch.column(name).to_numpy(zero_copy_only=False)
                 for name in ("arxiv_id", "citation_key"))
    if len(ids):
        cuts = np.flatnonzero((ids[1:] != ids[:-1]) | (keys[1:] != keys[:-1])) + 1
        bounds = np.r_[0, cuts, len(ids)].tolist()
        for first, last in zip(bounds[:-1], bounds[1:]):
            yield (ids[first], keys[first]), slice(first, last)


def transform_partition(origin, part, mapping, pairs_out=None, ledger_out=None):
    """Return mask counts while writing new files, or checking existing output."""
    pf = pq.ParquetFile(origin)
    schema = assert_schema(pf)
    require(tuple(schema.names) == META + FEATURES, "Wrong Original prepared schema")
    checking = pairs_out.is_file() and ledger_out.is_file()
    if not checking:
        require(not pairs_out.exists() and not ledger_out.exists(), "Refusing to replace masked outputs")
    compare_batches = (iter(pq.ParquetFile(pairs_out).iter_batches(batch_size=BATCH_SIZE)) if checking else None)
    compare_ledger = (iter(row for batch in pq.ParquetFile(ledger_out).iter_batches(batch_size=BATCH_SIZE)
                           for row in batch.to_pylist()) if checking else None)
    if checking:
        require(pq.ParquetFile(ledger_out).schema_arrow.equals(QUERY_SCHEMA), "Wrong mask query ledger schema")
    pair_writer = None if checking else pq.ParquetWriter(pairs_out, schema, compression="zstd")
    ledger_writer = None if checking else pq.ParquetWriter(ledger_out, QUERY_SCHEMA, compression="zstd")
    counts, seen, pending = {}, set(), []
    key, group, changed, gt, positive, refs, total_pairs = None, None, False, None, 0, set(), 0

    def flush():
        if pending and ledger_writer is not None:
            ledger_writer.write_table(pa.Table.from_pylist(pending, schema=QUERY_SCHEMA))
            pending.clear()

    def finish():
        if key is None:
            return
        item = mapping[key[0]]
        summary = counts.setdefault((item["range"], item["label_source"]), Counter())
        summary.update({"queries": 1, "selected": int(group is not None), "changed": int(changed),
                        "selected_but_no_effect": int(group is not None and not changed),
                        "eligible": positive, "pairs": len(refs)})
        if group is not None:
            summary[f"selected_{group}"] += 1
            summary[f"changed_{group}"] += int(changed)
        row = dict(arxiv_id=key[0], citation_key=key[1], mask_group=group,
                   feature_changed=changed, groundtruth_arxiv_id=gt, positive=positive)
        if checking:
            require(next(compare_ledger, None) == row, "Mask query ledger row mismatch")
        else:
            pending.append(row)
            if len(pending) >= BATCH_SIZE:
                flush()

    try:
        for batch in pf.iter_batches(batch_size=BATCH_SIZE):
            groups = np.zeros(batch.num_rows, dtype=np.int8)
            blocks = list(block_keys(batch))
            require(set(batch.column("partition").to_pylist()) == {part}, f"Partition markers differ in {part}")
            for query, segment in blocks:
                assigned = assignment(*query)
                if assigned:
                    groups[segment] = GROUPS.index(assigned) + 1
            masked, change_mask = masked_batch(batch, groups)
            if checking:
                actual = next(compare_batches, None)
                require(actual is not None and actual.equals(masked), "Masked pairs differ from the policy")
            else:
                pair_writer.write_batch(masked)
            for query, segment in blocks:
                if query != key:
                    finish()
                    require(query not in seen, "Repeated query in Original prepared split")
                    seen.add(query)
                    require(mapping[query[0]]["partition"] == part, "Publication leaked across partitions")
                    key = query
                    assigned_id = groups[segment.start]
                    group = GROUPS[assigned_id - 1] if assigned_id else None
                    changed, gt, positive, refs = False, batch.column("groundtruth_arxiv_id")[segment.start].as_py(), 0, set()
                first, n = segment.start, segment.stop - segment.start
                candidates = batch.column("ref_arxiv_id").slice(first, n).to_pylist()
                labels = batch.column("label").slice(first, n).to_pylist()
                truths = batch.column("groundtruth_arxiv_id").slice(first, n).to_pylist()
                require(all(ref and truth == gt and label == int(gt is not None and ref == gt)
                            for ref, truth, label in zip(candidates, truths, labels)), "Original GT/label mismatch")
                new_refs = set(candidates)
                require(len(new_refs) == n and not refs.intersection(new_refs), "Duplicate candidate in query")
                refs.update(new_refs)
                positive += sum(labels)
                changed |= bool(change_mask[segment].any())
                total_pairs += n
        finish()
        flush()
        if checking:
            require(next(compare_batches, None) is None and next(compare_ledger, None) is None,
                    "Extra output pairs or query ledger rows")
    finally:
        if pair_writer is not None:
            pair_writer.close()
            ledger_writer.close()
    return {"pairs": total_pairs, "queries": len(seen),
            "groups": [{"range": ran, "label_source": source, **stats}
                       for (ran, source), stats in sorted(counts.items())]}


def prepare(run, baseline_run, input_dir, metadata_dir, policy_path, qa_path, expected_split=SPLIT_SHA):
    require(not run.exists(), f"Run already exists: {run}")
    require(not any(run.resolve().is_relative_to(root.resolve()) for root in (baseline_run, input_dir, metadata_dir)),
            "Run output must be outside locked input folders")
    verify_policy(policy_path)
    split, mapping = baseline_lock(baseline_run, expected_split)
    qa = read_json(qa_path)
    require(qa["status"] == "PASS" and qa["policy_sha256"] == sha(policy_path)
            and qa["baseline_split_sha256"] == expected_split
            and qa["baseline_manifest_sha256"] == sha(baseline_run / "split_manifest.json")
            and set(qa["ranges"]) == set(RANGES)
            and all(row["status"] == "PASS" for row in qa["ranges"].values()), "Gate A did not pass")
    drive, metadata = input_dir / "drive_sources.json", metadata_dir / "drive_metadata.json"
    require(sha(drive) == qa["source_manifest_sha256"] and sha(metadata) == qa["metadata_manifest_sha256"],
            "Source or metadata inventories changed")
    records, meta = read_json(drive)["ranges"], read_json(metadata)["ranges"]
    sources = {}
    for ran in RANGES:
        paths = metadata_paths(input_dir, metadata_dir, records, meta, ran)
        require(qa["ranges"][ran]["doi_reference_enrichment_verified"] ==
                ("references_raw_response.json" in paths), f"{ran}: preflight enrichment evidence changed")
        sources[ran] = {name: sha(path) for name, path in paths.items()}
        require(sources[ran]["dataset_pairs.parquet"] == split["source_pairs"][f"R{ran[-1]}"]["sha256"],
                f"{ran}: source pair snapshot differs from Original")
    parent = next(path for path in run.resolve().parents if path.exists())
    require(shutil.disk_usage(parent).free > 2 * 1024**3,
            "Insufficient disk space for masking and temporary outputs")
    run.mkdir(parents=True, exist_ok=False)
    out = run / "prepared"
    out.mkdir()
    for src, dest in ((baseline_run / "publication_split.csv", run / "publication_split.csv"),
                      (qa_path, run / "source_audit.json"), (policy_path, run / "masking_policy.json")):
        with src.open("rb") as stream, dest.open("xb") as target:
            shutil.copyfileobj(stream, target)
    require(sha(run / "publication_split.csv") == expected_split, "Copied split differs")
    partitions = {}
    for part in PARTITIONS:
        source, info = partition_paths(baseline_run, part)
        pairs, ledger = out / f"{part}_pairs.parquet", out / f"{part}_mask_queries.parquet"
        stats = transform_partition(source, part, mapping, pairs, ledger)
        require(stats["pairs"] == info["pairs"] and stats["queries"] == info["queries"],
                f"Masked {part} changed the number of pairs or queries")
        require(sha(source) == info["sha256"], f"Original {part} changed during Prepare")
        partitions[part] = {
            **stats, "original_sha256": info["sha256"], "pairs_sha256": sha(pairs),
            "queries_sha256": sha(ledger),
        }
        print(f"[PREPARE] {part}: {stats['pairs']:,} pairs, {stats['queries']:,} queries", flush=True)
    write_json(run / "masking_manifest.json", {
        "status": "PASS", "protocol": PROTOCOL, "run_id": run.name,
        "source_audit_sha256": sha(run / "source_audit.json"), "policy_sha256": sha(run / "masking_policy.json"),
        "split_sha256": expected_split, "baseline_manifest_sha256": qa["baseline_manifest_sha256"],
        "features": list(FEATURES), "sources": sources, "partitions": partitions, "code": code_hashes(),
        "frozen_evaluation": split["evaluation"], "fixture": expected_split != SPLIT_SHA,
    })
