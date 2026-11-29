#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Read-only audit of already exported 5-Range M3 predictions.parquet.

Verifies existing Parquet bytes, schema, counts, unique query keys, Top-5
structural integrity, provenance, and the exporter manifest. Does not train,
rank, evaluate MRR, open GT labels from Test, or modify any file.

PowerShell from project root, with the existing .venv:
    python .\M3_GLOBAL5_PREDICTIONS_AUDIT_READONLY_V2.py --repo .

To select one folder explicitly:
    python .\M3_GLOBAL5_PREDICTIONS_AUDIT_READONLY_V2.py --repo . `
      --global-dir .\outputs\global5_predictions_01

If the original exporter manifest is stored elsewhere, pass --manifest PATH.
Missing manifests are warnings (not silent PASS); all Parquet bytes must still
match the frozen SHA256 before we audit the Parquet contents.

Requires only pyarrow (already available in the project venv).
If there is more than one matching Global5 artifact, the script refuses to
choose one silently. The older Range-1 step48 file is deliberately ignored.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
from pathlib import Path

COLS = ["arxiv_id", "partition", "citation_key", "groundtruth_arxiv_id",
        "cand_1", "cand_2", "cand_3", "cand_4", "cand_5"]
CANDS = COLS[4:]
COUNTS = {"train": 790_739, "valid": 64, "test": 59}
TOTAL = sum(COUNTS.values())
EXPECTED_SPLIT_SHA = "4e88d61e8c028eb5a3c4c20de174c717a59b623940b7ebddd9a88e2d0e96771b"
EXPECTED_MODEL_SHA = "b6a1997fb354b411ff34c6923ab255a62687486f8588828cf253a8e4e0222732"
EXPECTED_PREDS_SHA = "db02fd5eb79b06b1d67ac4cae619fce49523f066372dd630a2986b732d18f5e1"
EXPECTED_PREP = {
    "train": (23_221_640, 790_739, "495786dbe6a23e605430e9e216ff0402f3625400e88e6e8c69a116be7c34510e"),
    "valid": (4_104, 64, "d7018a228a9887b898d15fd88ee9f62821d392705f0eaa510a9bd90f1effbe85"),
    "test": (5_402, 59, "e070c20c2b92843d90590594ce9649a3087a826f453465ed9cdc95d553d70ba1"),
}


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise RuntimeError("[FAIL] " + msg)


def filehash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def find_global_dir(repo: Path, selected: Path | None) -> Path:
    if selected is not None:
        p = selected.resolve()
        check(p.is_dir(), f"Missing selected global folder: {p}")
        return p
    # FIX V2: Identify candidates by actual Parquet presence, not by manifest presence.
    # A missing manifest must not suppress a file whose bytes can be checked independently.
    candidates = sorted(m.parent for m in (repo / "outputs").glob(
        "global5_predictions_*/predictions.parquet"))
    check(bool(candidates), "No global5_predictions_*/predictions.parquet found. "
          "Inspect outputs/ and supply --global-dir explicitly.")
    if len(candidates) != 1:
        print("[CHOICES] Found more than one Global5 predictions folder:", flush=True)
        for p in candidates:
            print(" -", p, flush=True)
        raise RuntimeError("[FAIL] Choose one with --global-dir; no silent selection")
    return candidates[0]


def verify_manifest(manifest: dict) -> None:
    check(manifest.get("status") == "PASS", "Exporter status != PASS")
    check(manifest.get("scope") == "5 ranges unified", "Not the 5-Range export")
    check(manifest.get("primary") == "LR13", "Primary model is not frozen LR13")
    check(manifest.get("no_data_change_or_model_tuning") is True,
          "No confirmed frozen data/model claim in manifest")
    check(manifest.get("model_sha256") == EXPECTED_MODEL_SHA,
          "Model hash differs from frozen Global5 LR13")
    check(manifest.get("split_csv_sha256") == EXPECTED_SPLIT_SHA,
          "Publication split hash differs from frozen Global5 split")
    check(manifest.get("predictions_sha256") == EXPECTED_PREDS_SHA,
          "Predictions SHA256 differs from previously verified PASS export")
    check(manifest.get("schema") == COLS,
          "Incorrect columns in predictions manifest")
    check(manifest.get("predictions_rows") == TOTAL,
          f"Expected manifest row count {TOTAL:,}")
    check(manifest.get("partition_query_counts") == COUNTS,
          f"Wrong manifest partition query counts: {manifest.get('partition_query_counts')}")
    check(manifest.get("known_gt_outside_pool_count") == 3,
          "Known-GT-outside-pool count changed from frozen manifest")
    for p, (pairs, queries, digest) in EXPECTED_PREP.items():
        spec = manifest.get("prepared_manifest", {}).get(p, {})
        check(spec.get("pairs") == pairs, f"Prepared {p} pair count changed")
        check(spec.get("queries") == queries, f"Prepared {p} query count changed")
        check(spec.get("sha256") == digest, f"Prepared {p} hash changed")
    print("[PASS] Frozen Global5 export manifest: LR13, split/model/data hashes, "
          f"{TOTAL:,} rows", flush=True)


def validate_record(row: dict, seen: set[tuple[str, str]], pubsplit: dict[str, str], counts: collections.Counter) -> None:
    pub, part, key = row["arxiv_id"], row["partition"], row["citation_key"]
    check(isinstance(pub, str) and bool(pub), "Empty arxiv_id")
    check(isinstance(key, str) and bool(key), "Empty citation_key")
    check(part in COUNTS, f"Invalid partition {part!r}")
    ident = (pub, key)
    check(ident not in seen, f"Duplicate prediction query: {ident}")
    seen.add(ident)
    if pub in pubsplit:
        check(pubsplit[pub] == part, f"Publication split leakage: {pub}")
    else:
        pubsplit[pub] = part
    candidates = [row[col] for col in CANDS if row[col] is not None]
    check(bool(candidates), f"Empty Top-5 for {ident}")
    check(len(candidates) == len(set(candidates)), f"Duplicate candidate within Top-5: {ident}")
    for i, c in enumerate(candidates):
        check(isinstance(c, str) and bool(c), f"Empty candidate at {ident} / {i+1}")
    # Ensure candidate columns are left-packed (no holes in Top-5).
    vals = [row[col] for col in CANDS]
    check(vals == candidates + [None] * (5 - len(candidates)), f"Top-5 has internal null gap: {ident}")
    gt = row["groundtruth_arxiv_id"]
    check(gt is None or (isinstance(gt, str) and bool(gt)), f"Invalid nullable GT: {ident}")
    counts[part] += 1


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", type=Path, required=True, help="Repository root containing outputs/")
    p.add_argument("--global-dir", type=Path, default=None, help="Exact global5_predictions_* output folder")
    p.add_argument("--manifest", type=Path, default=None,
                   help="Optional path to the original Global5 predictions manifest if stored elsewhere")
    p.add_argument("--batch-size", type=int, default=50_000)
    args = p.parse_args()
    check(1_000 <= args.batch_size <= 200_000, "--batch-size must be 1,000..200,000")
    repo = args.repo.resolve()
    check(repo.is_dir(), f"Missing repo root: {repo}")
    found = sorted((repo / "outputs").rglob("predictions.parquet"))
    print("[FOUND] Existing prediction artifacts:", flush=True)
    for f in found:
        print(f" - {f} ({f.stat().st_size:,} bytes)", flush=True)
    folder = find_global_dir(repo, args.global_dir)
    mf_path = args.manifest.resolve() if args.manifest else folder / "global5_predictions_manifest.json"
    parquet_path = folder / "predictions.parquet"
    check(parquet_path.is_file(), f"Global5 predictions Parquet missing: {parquet_path}")
    print(f"[SELECTED] {parquet_path}", flush=True)
    has_manifest = mf_path.is_file()
    if args.manifest is not None:
        check(has_manifest, f"Explicit --manifest path is missing: {mf_path}")
    if has_manifest:
        manifest = json.loads(mf_path.read_text(encoding="utf-8-sig"))
        verify_manifest(manifest)
        print(f"[PASS] Original exporter manifest found: {mf_path}", flush=True)
    else:
        print(f"[WARN] Exporter manifest NOT FOUND: {mf_path}", flush=True)
        print("[WARN] Continuing byte/schema/row audit using the independently archived "
              "frozen SHA256; provenance manifest must be restored for final handoff.", flush=True)
    actual_hash = filehash(parquet_path)
    check(actual_hash == EXPECTED_PREDS_SHA,
          f"Predictions Parquet bytes differ from frozen Global5 export. "
          f"Actual SHA256={actual_hash}; expected={EXPECTED_PREDS_SHA}")
    if has_manifest:
        check(actual_hash == manifest["predictions_sha256"],
              f"Predictions Parquet does not match manifest SHA256: {actual_hash}")
    print("[PASS] predictions.parquet SHA256 matches frozen Global5 export", flush=True)

    import pyarrow as pa
    import pyarrow.parquet as pq
    pf = pq.ParquetFile(parquet_path)
    schema = pf.schema_arrow
    check(schema.names == COLS, f"Unexpected actual Parquet columns: {schema.names}")
    check(pf.metadata.num_rows == TOTAL,
          f"Actual Parquet row count {pf.metadata.num_rows:,}, expected {TOTAL:,}")
    for name in COLS:
        ty = schema.field(name).type
        if name == "partition":
            check(pa.types.is_dictionary(ty) and pa.types.is_string(ty.value_type),
                  "Partition column is not Arrow dictionary<string>")
        else:
            check(pa.types.is_string(ty), f"Column {name} is not string: {ty}")
    for name in ("arxiv_id", "partition", "citation_key"):
        check(schema.field(name).nullable is False, f"Required key field nullable: {name}")
    print("[PASS] Exactly 9 Parquet schema columns and 790,862 rows", flush=True)

    seen: set[tuple[str, str]] = set()
    pubsplit: dict[str, str] = {}
    counts: collections.Counter = collections.Counter()
    total = 0
    for batch in pf.iter_batches(batch_size=args.batch_size, columns=COLS):
        d = batch.to_pydict()
        for idx in range(batch.num_rows):
            row = {col: d[col][idx] for col in COLS}
            validate_record(row, seen, pubsplit, counts)
        total += batch.num_rows
        if total // 200_000 > (total - batch.num_rows) // 200_000:
            print(f"[SCAN] {total:,}/{TOTAL:,} rows", flush=True)
    check(total == TOTAL and len(seen) == TOTAL, "Missing or duplicate query rows")
    check(dict(counts) == COUNTS, f"Actual partition counts differ: {dict(counts)}")
    print(f"[PASS] All {TOTAL:,} query rows unique, Top-5 structurally valid", flush=True)
    print(f"[PASS] Partition counts train={counts['train']:,} "
          f"valid={counts['valid']:,} test={counts['test']:,}", flush=True)
    print(f"[PASS] {len(pubsplit):,} distinct publications; no publication crosses splits", flush=True)

    exceptions_path = folder / "known_gt_outside_pool.csv"
    has_exceptions = exceptions_path.is_file()
    if has_exceptions:
        with exceptions_path.open("r", encoding="utf-8-sig", newline="") as f:
            records = list(csv.DictReader(f))
        check(len(records) == 3, f"Expected 3 known-GT-outside-pool records, got {len(records)}")
        print("[PASS] Known-GT-outside-pool exceptions = 3 (file exists)", flush=True)
    else:
        print(f"[WARN] Missing exception report {exceptions_path}; "
              "known-GT-outside-pool count cannot be cross-checked from that file", flush=True)
    if has_manifest and has_exceptions:
        print("[SUCCESS] Global5 predictions + provenance verified READ ONLY; "
              "NO model fit; NO Test MRR evaluation", flush=True)
    else:
        print("[SUCCESS] Global5 predictions data verified READ ONLY against frozen SHA256. "
              "HANDOFF INCOMPLETE: restore missing manifest/report files noted as [WARN]. "
              "NO model fit; NO Test MRR evaluation", flush=True)


if __name__ == "__main__":
    main()
