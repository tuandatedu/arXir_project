#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""M3 Range-1 Hard Validation: prepare a NEW diagnostic split from ORIGINAL TRAIN ONLY.

NO modeling, NO model files, NO original valid/test files, NO original data modification.
The held-out pubs were selected using the ORIGINAL TRAIN difficulty audit. Hence this
is a development / diagnostic holdout, NOT a blind Test or unbiased performance claim.

Run from the existing project root (PowerShell, activated .venv):
 python .\M3_R1_HARD_VALID_PREPARE.py `
   --train-parquet .\data\range_1\prepared_dataset\train_pairs.parquet `
   --preflight-manifest .\outputs\r1v2_preflight\range1_v2_preflight.json `
   --difficulty-summary .\outputs\r1_train_difficulty_01\r1_difficulty_summary.json `
   --out-dir .\outputs\r1_hardval_prepared_01

Outputs, never overwriting existing directories:
  hard_train_pairs.parquet, hard_valid_pairs.parquet,
  r1_hardval_prepared_manifest.json

The original official Range-1 valid_pairs.parquet / test_pairs.parquet remain untouched.
Training from the new hard_train_pairs requires fitting completely new models.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

PROTO = "M3_R1_HARD_VALID_PREPARE_READONLY_V1_2026-11-29"
MANUAL = "2609.39989"
AUTOMATIC = "2609.39546"
SELECTED = {MANUAL, AUTOMATIC}
EXPECTED = {
    "all_pairs": 4_182_142,
    "all_queries": 142_107,
    "all_publications": 3_664,
    "hard_pairs": {MANUAL: 5_360, AUTOMATIC: 1_840},
    "hard_queries": {MANUAL: 20, AUTOMATIC: 80},
    "hard_positives": {MANUAL: 18, AUTOMATIC: 16},
}


def require(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--train-parquet", required=True, type=Path)
    ap.add_argument("--preflight-manifest", required=True, type=Path)
    ap.add_argument("--difficulty-summary", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--batch-size", type=int, default=75_000)
    return ap.parse_args()


def main():
    args = parse_args()
    src = args.train_parquet.resolve()
    mf = args.preflight_manifest.resolve()
    difficulty = args.difficulty_summary.resolve()
    out = args.out_dir.resolve()

    require(args.batch_size > 0, "--batch-size must be positive")
    require(src.is_file() and src.name == "train_pairs.parquet", "Input MUST be original train_pairs.parquet")
    require(mf.is_file() and difficulty.is_file(), "Missing PASS preflight/difficulty manifest")
    require(not out.exists(), "Refusing to overwrite output directory; choose a fresh --out-dir")
    require(out != src.parent and not out.is_relative_to(src.parent), "Output must be outside the source folder")

    pre = json.loads(mf.read_text(encoding="utf-8-sig"))
    diff = json.loads(difficulty.read_text(encoding="utf-8-sig"))
    require(pre.get("status") == "PASS" and pre.get("protocol") == "M3_RANGE1_V2_2026-11-27", "Wrong Range-1 v2 preflight")
    require(diff.get("status") == "PASS" and diff.get("protocol") == "M3_R1_TRAIN_DIFFICULTY_READ_ONLY_V1", "Wrong difficulty audit")
    actual_sha = sha256(src)
    require(actual_sha == pre["split"]["train"]["sha256"] == diff["train_sha256"], "Train SHA256 mismatch: data was changed")
    require(int(pre["split"]["train"]["pairs"]) == EXPECTED["all_pairs"], "Unexpected original Train pairs in preflight")
    require(diff["train_pairs"] == EXPECTED["all_pairs"], "Unexpected Train pairs in difficulty audit")
    require(diff["train_queries"] == EXPECTED["all_queries"], "Unexpected Train queries in difficulty audit")
    require(diff["train_publications"] == EXPECTED["all_publications"], "Unexpected original Train publications")

    # Deliberately import Parquet only after source/manifest checks.
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(src)
    fields = set(pf.schema_arrow.names)
    necessary = {"arxiv_id", "partition", "citation_key", "ref_arxiv_id", "groundtruth_arxiv_id", "label"}
    require(necessary.issubset(fields), f"Missing pair columns: {necessary - fields}")
    require(pf.metadata.num_rows == EXPECTED["all_pairs"], "Unexpected Parquet row count")
    keep_ids = pa.array(sorted(SELECTED), type=pa.string())

    out.mkdir(parents=True, exist_ok=False)
    train_out = out / "hard_train_pairs.parquet"
    hard_out = out / "hard_valid_pairs.parquet"
    writers = {}
    pairs = Counter()
    positives = Counter()
    query_keys = {MANUAL: set(), AUTOMATIC: set()}
    known_gts = {MANUAL: {}, AUTOMATIC: {}}
    try:
        for batch_i, batch in enumerate(pf.iter_batches(batch_size=args.batch_size), start=1):
            t = pa.Table.from_batches([batch])
            require(pc.all(pc.equal(t["partition"], "train")).as_py(), "Input includes non-TRAIN partition")
            m = pc.is_in(t["arxiv_id"], value_set=keep_ids)
            tr = t.filter(pc.invert(m))
            va = t.filter(m)
            for label, chunk, path in (("train", tr, train_out), ("hard_valid", va, hard_out)):
                if chunk.num_rows == 0:
                    continue
                if label not in writers:
                    writers[label] = pq.ParquetWriter(path, pf.schema_arrow, compression="zstd")
                writers[label].write_table(chunk)
                pairs[label] += chunk.num_rows
                positives[label] += pc.sum(pc.cast(chunk["label"], pa.int64())).as_py() or 0
            if va.num_rows:
                pids = va["arxiv_id"].to_pylist()
                keys = va["citation_key"].to_pylist()
                gt = va["groundtruth_arxiv_id"].to_pylist()
                for pid, key, target in zip(pids, keys, gt):
                    require(pid in SELECTED, f"Unexpected hard publication {pid}")
                    query_keys[pid].add(str(key))
                    signature = "" if target is None else str(target)
                    q = known_gts[pid]
                    if key in q:
                        require(q[key] == signature, f"Inconsistent target {pid}/{key}")
                    else:
                        q[key] = signature
            if batch_i % 12 == 0:
                print(f"[SCAN] {pairs['train'] + pairs['hard_valid']:,}/{EXPECTED['all_pairs']:,} original Train pairs", flush=True)
    finally:
        for writer in writers.values():
            writer.close()

    require(set(writers) == {"train", "hard_valid"}, "Missing split output")
    require(pairs["train"] + pairs["hard_valid"] == EXPECTED["all_pairs"], "Pair count lost or duplicated")
    hard_row_counts = {pid: len(query_keys[pid]) for pid in SELECTED}
    require(hard_row_counts == EXPECTED["hard_queries"], f"Wrong hard query counts: {hard_row_counts}")
    require(pairs["hard_valid"] == sum(EXPECTED["hard_pairs"].values()), "Hard pair count differs from audited source")

    # Independently check exact per-publication pair and label counts in the small output.
    hard = pq.read_table(hard_out, columns=["arxiv_id", "label", "citation_key"])
    for pid in SELECTED:
        mask = pc.equal(hard["arxiv_id"], pid)
        num = pc.sum(pc.cast(mask, pa.int64())).as_py()
        yy = pc.sum(pc.cast(hard["label"].filter(mask), pa.int64())).as_py()
        require(num == EXPECTED["hard_pairs"][pid], f"{pid}: expected {EXPECTED['hard_pairs'][pid]} pairs, got {num}")
        require(yy == EXPECTED["hard_positives"][pid], f"{pid}: expected {EXPECTED['hard_positives'][pid]} positives, got {yy}")
    require(positives["hard_valid"] == sum(EXPECTED["hard_positives"].values()), "Hard positive count mismatch")
    require(positives["train"] == 75_679 - positives["hard_valid"], "Train positives after exclusion mismatch")

    report = {
        "status": "PASS",
        "protocol": PROTO,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source_original_train": {"path": str(src), "sha256": actual_sha,
                                  "pairs": EXPECTED["all_pairs"], "queries": EXPECTED["all_queries"],
                                  "publications": EXPECTED["all_publications"]},
        "selection": {"manual": MANUAL, "automatic": AUTOMATIC,
                      "selection_basis": "Original Train diagnostic B2 ranking errors; NOT independent/blind Test"},
        "partition": {
            "development_train": {"path": str(train_out), "sha256": sha256(train_out),
                                  "pairs": pairs["train"], "positive_pairs": positives["train"],
                                  "queries": EXPECTED["all_queries"] - sum(hard_row_counts.values()),
                                  "publications": EXPECTED["all_publications"] - 2},
            "hard_validation": {"path": str(hard_out), "sha256": sha256(hard_out),
                                "pairs": pairs["hard_valid"], "positive_pairs": positives["hard_valid"],
                                "queries": sum(hard_row_counts.values()), "publications": 2,
                                "query_counts_by_publication": hard_row_counts,
                                "positive_pairs_by_publication": EXPECTED["hard_positives"]},
        },
        "constraints": {
            "only_original_train_read": True,
            "original_train_untouched": True,
            "old_valid_test_not_opened": True,
            "no_training": True,
            "not_an_independent_test": True,
            "must_refit_new_models_before_hard_validation": True,
            "do_not_merge_with_official_test_metrics": True,
            "source_partition_column_note": "Both files retain source 'train' in partition; they are diagnostic subsets only."
        },
        "reason": "M3 official split remains unchanged; this is a separate diagnostic experiment.",
    }
    (out / "r1_hardval_prepared_manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[PASS] Hard Validation: {pairs['hard_valid']:,} pairs / {sum(hard_row_counts.values())} queries / 2 pubs; positives={positives['hard_valid']}")
    print(f"[PASS] Development Train: {pairs['train']:,} pairs / {report['partition']['development_train']['queries']:,} queries; positives={positives['train']}")
    print("[SUCCESS] " + str(out / "r1_hardval_prepared_manifest.json"))
    print("[NOTE] DO NOT run old model script on original Train or claim Hard Validation is independent Test.")

if __name__ == "__main__":
    main()
