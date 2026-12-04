"""Tạo biến thể thực nghiệm cho weak negatives (auto_no_match).

Pipeline chính vẫn giữ ``auto_no_match`` như all-negative pairs để tái lập
(baseline). Module này đọc một snapshot đã khóa và sinh thêm các biến thể
**chỉ cho Train/Valid**:

- ``drop``: bỏ toàn bộ cặp của query ``auto_no_match``.
- ``downweight``: giữ một tỉ lệ query ``auto_no_match`` (mặc định 50%) theo
  hash tất định; mọi cặp của cùng query được giữ/bỏ cùng nhau.

Không sửa Test và không ghi đè snapshot gốc. Dùng ``auto_abstentions.parquet``
để nhận diện query weak-negative (manual no_match không bị ảnh hưởng).

Ví dụ:
    python -m src.m3_matching.weak_negative \
        --prepared-dir data/range_1/prepared_dataset \
        --output-dir data/range_1/prepared_dataset_weak \
        --keep-fraction 0.5
"""

from __future__ import annotations

import argparse
import hashlib
import os
import json
import logging
import time
import uuid
from pathlib import Path

LOG = logging.getLogger(__name__)

KEY_SEP = "\x1f"
_ALLOWED_SPLITS = ("train", "valid")


def _validate_variant_splits(splits: tuple[str, ...]) -> None:
    bad = [split for split in splits if split not in _ALLOWED_SPLITS]
    if bad:
        raise ValueError(
            "Chỉ tạo biến thể cho Train/Valid; không dùng Test để chọn "
            f"phương pháp (nhận: {bad})."
        )


def _weak_query_keys(abstentions_path: Path) -> set[str]:
    import pyarrow.parquet as pq

    if not Path(abstentions_path).is_file():
        raise FileNotFoundError(
            f"Thiếu auto_abstentions.parquet: {abstentions_path}"
        )
    table = pq.read_table(
        abstentions_path, columns=["arxiv_id", "citation_key"]
    )
    return {
        f"{a}{KEY_SEP}{c}"
        for a, c in zip(
            table["arxiv_id"].to_pylist(), table["citation_key"].to_pylist()
        )
    }


def _downweight_keep(keys: set[str], keep_fraction: float, seed: int) -> set[str]:
    """Chọn tất định theo hash để cùng seed luôn cho cùng tập query."""
    if not 0.0 <= keep_fraction <= 1.0:
        raise ValueError("keep_fraction phải nằm trong [0, 1].")
    threshold = int(keep_fraction * 10_000)
    kept: set[str] = set()
    for key in keys:
        digest = hashlib.sha256(f"{seed}:{key}".encode("utf-8")).digest()
        if int.from_bytes(digest[:8], "big") % 10_000 < threshold:
            kept.add(key)
    return kept


def _write_variant(
    pairs_path: Path,
    output_path: Path,
    weak_keys: set[str],
    drop_keys: set[str],
    policy: str,
) -> dict[str, int]:
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    weak_array = pa.array(sorted(weak_keys)) if weak_keys else None
    drop_array = pa.array(sorted(drop_keys)) if drop_keys else None
    input_rows = output_rows = positive_rows = dropped_rows = 0
    input_positives = 0
    weak_queries_seen: set[str] = set()
    tmp_path = output_path.with_name(output_path.name + ".tmp")
    if tmp_path.exists():
        tmp_path.unlink()
    writer = None
    try:
        parquet = pq.ParquetFile(pairs_path)
        schema = parquet.schema_arrow
        for batch in parquet.iter_batches(batch_size=200_000):
            input_rows += batch.num_rows
            labels = batch.column("label")
            input_positives += int(pc.sum(labels).as_py() or 0)

            combined = None
            if weak_array is not None:
                combined = pc.binary_join_element_wise(
                    batch.column("arxiv_id"),
                    batch.column("citation_key"),
                    KEY_SEP,
                )
                is_weak = pc.is_in(combined, value_set=weak_array)
                weak_rows = batch.filter(is_weak)
                if weak_rows.num_rows:
                    weak_pos = int(
                        pc.sum(weak_rows.column("label")).as_py() or 0
                    )
                    if weak_pos:
                        raise RuntimeError(
                            "Weak-negative key có label 1; từ chối tạo biến thể."
                        )
                    weak_queries_seen.update(
                        pc.unique(
                            pc.binary_join_element_wise(
                                weak_rows.column("arxiv_id"),
                                weak_rows.column("citation_key"),
                                KEY_SEP,
                            )
                        ).to_pylist()
                    )

            if drop_array is None:
                filtered = batch
            else:
                if combined is None:
                    combined = pc.binary_join_element_wise(
                        batch.column("arxiv_id"),
                        batch.column("citation_key"),
                        KEY_SEP,
                    )
                is_drop = pc.is_in(combined, value_set=drop_array)
                filtered = batch.filter(pc.invert(is_drop))
            output_rows += filtered.num_rows
            if filtered.num_rows:
                positive_rows += int(
                    pc.sum(filtered.column("label")).as_py() or 0
                )
                if writer is None:
                    writer = pq.ParquetWriter(
                        tmp_path, schema, compression="zstd"
                    )
                writer.write_batch(filtered)
    except Exception:
        if writer is not None:
            writer.close()
            writer = None
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        if writer is not None:
            writer.close()

    if writer is None:
        pq.write_table(
            pa.Table.from_pylist([], schema=schema), tmp_path,
            compression="zstd",
        )

    if positive_rows != input_positives:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(
            "Biến thể làm đổi số positive: "
            f"{positive_rows} != {input_positives}."
        )

    os.replace(tmp_path, output_path)
    dropped_rows = input_rows - output_rows
    return {
        "input_rows": input_rows,
        "output_rows": output_rows,
        "positive_rows": positive_rows,
        "weak_rows_dropped": dropped_rows,
        "weak_queries": len(weak_queries_seen),
        "policy": policy,
    }


def create_doi_ablation_variant(
    prepared_dir: Path,
    output_dir: Path,
    splits: tuple[str, ...] = ("train", "valid"),
) -> dict:
    """Tạo biến thể ``doi_match = 0`` cho Train/Valid (DOI ablation)."""
    _validate_variant_splits(splits)
    import pyarrow as pa
    import pyarrow.parquet as pq

    prepared_dir = Path(prepared_dir)
    output_dir = Path(output_dir)
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(
            f"Output folder is not empty; refusing to overwrite: {output_dir}"
        )
    output_dir.mkdir(parents=True, exist_ok=True)

    report: dict = {
        "prepared_dir": str(prepared_dir),
        "output_dir": str(output_dir),
        "feature": "doi_match",
        "note": "Đặt doi_match=0 để đo đóng góp của DOI; không dùng Test để chọn model.",
        "splits": {},
    }
    for split in splits:
        path = prepared_dir / f"{split}_pairs.parquet"
        if not path.is_file():
            raise FileNotFoundError(path)
        out_path = output_dir / f"{split}_pairs_doi0.parquet"

        parquet = pq.ParquetFile(path)
        schema = parquet.schema_arrow
        field_idx = schema.get_field_index("doi_match")
        if field_idx < 0:
            raise ValueError(f"{path} không có cột doi_match.")
        doi_type = schema.field(field_idx).type
        tmp_path = out_path.with_name(out_path.name + ".tmp")
        if tmp_path.exists():
            tmp_path.unlink()
        writer = None
        rows = 0
        try:
            for batch in parquet.iter_batches(batch_size=200_000):
                arrays = [
                    batch.column(i) if i != field_idx
                    else pa.array([0] * batch.num_rows, type=doi_type)
                    for i in range(batch.num_columns)
                ]
                new_batch = pa.RecordBatch.from_arrays(arrays, schema=batch.schema)
                if writer is None:
                    writer = pq.ParquetWriter(
                        tmp_path, schema, compression="zstd"
                    )
                writer.write_batch(new_batch)
                rows += batch.num_rows
        except Exception:
            if writer is not None:
                writer.close()
                writer = None
            tmp_path.unlink(missing_ok=True)
            raise
        finally:
            if writer is not None:
                writer.close()
        if writer is None:
            pq.write_table(
                pa.Table.from_pylist([], schema=schema), tmp_path,
                compression="zstd",
            )
        os.replace(tmp_path, out_path)
        report["splits"][split] = {"rows": rows, "output": str(out_path)}
        LOG.info("Đã tạo DOI ablation cho %s -> %s", split, out_path)

    report_path = output_dir / "doi_ablation_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def create_weak_negative_variants(
    prepared_dir: Path,
    output_dir: Path,
    keep_fraction: float = 0.5,
    seed: int = 42,
    splits: tuple[str, ...] = ("train", "valid"),
) -> dict:
    """Sinh biến thể drop/query-subsampling cho Train/Valid."""
    _validate_variant_splits(splits)
    prepared_dir = Path(prepared_dir)
    output_dir = Path(output_dir)
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(
            f"Output folder is not empty; refusing to overwrite: {output_dir}"
        )
    output_dir.mkdir(parents=True, exist_ok=True)

    weak_keys = _weak_query_keys(prepared_dir / "auto_abstentions.parquet")
    kept_keys = _downweight_keep(weak_keys, keep_fraction, seed)
    drop_set = weak_keys
    downweight_drop = weak_keys - kept_keys

    report: dict = {
        "prepared_dir": str(prepared_dir),
        "output_dir": str(output_dir),
        "weak_queries_total": len(weak_keys),
        "downweight_keep_fraction": keep_fraction,
        "downweight_kept_queries": len(kept_keys),
        "seed": seed,
        "splits": {},
        "note": (
            "auto_no_match là weak negative do heuristic; 'downweight' ở đây là "
            "query-level subsampling (không phải sample_weight). Chỉ dùng "
            "Train/Valid, không dùng Test đã xem để chọn model."
        ),
    }

    for split in splits:
        pairs_path = prepared_dir / f"{split}_pairs.parquet"
        if not pairs_path.is_file():
            raise FileNotFoundError(pairs_path)

        drop_path = output_dir / f"{split}_pairs_weakdrop.parquet"
        down_path = output_dir / f"{split}_pairs_weakdown.parquet"
        report["splits"][split] = {
            "weakdrop": _write_variant(
                pairs_path, drop_path, weak_keys, drop_set, "drop"
            ),
            "weakdown": _write_variant(
                pairs_path, down_path, weak_keys, downweight_drop, "downweight"
            ),
        }
        LOG.info(
            "Đã tạo biến thể weak-negative cho %s -> %s, %s",
            split, drop_path, down_path,
        )

    report_path = output_dir / "weak_negative_variants.json"
    report["weak_queries_in_selected_splits"] = sum(
        entry["weakdrop"]["weak_queries"]
        for entry in report["splits"].values()
    )
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    LOG.info("Đã ghi báo cáo -> %s", report_path)
    return report


def _bundle_output(prepared_dir, final_out, runner, report_name: str):
    """Chạy variant trong thư mục tạm; chỉ publish khi mọi split thành công."""
    import shutil
    final_out = Path(final_out)
    if final_out.exists() and any(final_out.iterdir()):
        raise FileExistsError(
            f"Output folder is not empty; refusing to overwrite: {final_out}"
        )
    run_id = f"{time.strftime('%Y%m%dT%H%M%S')}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    work = final_out.with_name(final_out.name + f".tmp-{run_id}")
    if work.exists():
        shutil.rmtree(work)
    try:
        report = runner(prepared_dir, work)
        report_path = work / report_name
        if not report_path.is_file():
            raise RuntimeError(
                f"Variant runner không ghi {report_name} vào {work}."
            )
        payload_hashes = {
            str(item.relative_to(work)): _sha256_file(item)
            for item in sorted(work.rglob("*"))
            if item.is_file() and item.name != report_name
        }
        report["output_sha256"] = payload_hashes
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        bundle_manifest = {
            "report": report_name,
            "files": {
                str(item.relative_to(work)): _sha256_file(item)
                for item in sorted(work.rglob("*"))
                if item.is_file()
            },
        }
        (work / "bundle_manifest.json").write_text(
            json.dumps(bundle_manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if final_out.exists():
            final_out.rmdir()
        os.replace(work, final_out)
        return report
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_weak_negative_bundle(prepared_dir, output_dir, **kwargs):
    return _bundle_output(
        prepared_dir,
        output_dir,
        lambda p, o: create_weak_negative_variants(p, o, **kwargs),
        "weak_negative_variants.json",
    )


def create_doi_ablation_bundle(prepared_dir, output_dir, **kwargs):
    return _bundle_output(
        prepared_dir,
        output_dir,
        lambda p, o: create_doi_ablation_variant(p, o, **kwargs),
        "doi_ablation_report.json",
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
    )
    parser = argparse.ArgumentParser(
        description="Tạo biến thể weak-negative (drop/downweight) cho Train/Valid"
    )
    parser.add_argument("--prepared-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--keep-fraction", type=float, default=0.5)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    create_weak_negative_bundle(
        args.prepared_dir,
        args.output_dir,
        keep_fraction=args.keep_fraction,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
