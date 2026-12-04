"""Audit độc lập snapshot M3: FK, GT và candidate completeness.

Chạy sau khi publish (hoặc trên snapshot đã khóa) để kiểm tra nội dung thật
của Parquet, không chỉ footer/số dòng:

- ``arxiv_id`` / ``citation_key`` phải tồn tại trong BibTeX của chính paper.
- ``ref_arxiv_id`` phải tồn tại trong references của chính paper.
- positive pair phải có ``groundtruth_arxiv_id == ref_arxiv_id``.
- mỗi query phải có đủ số cặp bằng số reference arXiv duy nhất của paper
  (candidate completeness).

Ví dụ:
    python -m src.m3_matching.audit_snapshot \
        --prepared-dir data/range_1/prepared_dataset \
        --tables-dir data/range_1/tables
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from src.common.ids import normalize_arxiv_id
from src.common.io import read_json
from src.m3_matching.features import feature_names

LOG = logging.getLogger(__name__)


def _norm(value: Any) -> str | None:
    if value is None or not str(value).strip():
        return None
    try:
        return normalize_arxiv_id(str(value))
    except ValueError:
        return str(value).strip()


def _load_pools(tables_dir: Path) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    bibtex = read_json(Path(tables_dir) / "bibtex.json")
    references = read_json(Path(tables_dir) / "references.json")

    bib_keys: dict[str, set[str]] = {}
    for row in bibtex:
        pid = str(row.get("arxiv_id") or "").strip()
        key = str(row.get("citation_key") or "").strip()
        if pid and key:
            bib_keys.setdefault(pid, set()).add(key)

    ref_ids: dict[str, set[str]] = {}
    for row in references:
        pid = str(row.get("arxiv_id") or "").strip()
        ref_id = _norm(row.get("ref_arxiv_id_norm") or row.get("ref_arxiv_id"))
        if pid and ref_id:
            ref_ids.setdefault(pid, set()).add(ref_id)
    return bib_keys, ref_ids


def _row_hash(values: tuple) -> int:
    h = hashlib.blake2b(digest_size=16)
    for value in values:
        h.update(repr(value).encode("utf-8", "replace"))
        h.update(b"\x1f")
    return int.from_bytes(h.digest(), "big")


def _file_sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit_prepared_snapshot(
    prepared_dir: Path,
    tables_dir: Path,
    labels_dir: Path | None = None,
    batch_size: int = 200_000,
    max_errors: int = 20,
    verify_manifest: bool = True,
    exact_digest: bool = True,
) -> dict[str, Any]:
    import pyarrow.parquet as pq

    prepared_dir = Path(prepared_dir)
    bib_keys, ref_ids = _load_pools(tables_dir)
    report: dict[str, Any] = {
        "prepared_dir": str(prepared_dir),
        "tables_dir": str(tables_dir),
        "labels_dir": str(labels_dir) if labels_dir is not None else None,
        "splits": {},
        "errors": [],
        "n_errors": 0,
        "status": "PASS",
    }
    errors: list[str] = report["errors"]

    def add_error(message: str) -> None:
        report["n_errors"] += 1
        if max_errors > 0 and len(errors) < max_errors:
            errors.append(message)

    pub_splits: dict[str, set[str]] = {}
    total_rows = 0
    total_positives = 0
    seen_queries: set[tuple[str, str]] = set()
    seen_gt: dict[tuple[str, str], str | None] = {}
    seen_positives: dict[tuple[str, str], int] = {}
    split_feature_sums = {name: 0.0 for name in feature_names()}
    split_digests: dict[str, tuple[int, int]] = {}

    for split in ("train", "valid", "test"):
        path = prepared_dir / f"{split}_pairs.parquet"
        if not path.is_file():
            add_error(f"Thiếu file: {path}")
            continue

        rows = 0
        positives = 0
        part_feature_sums = {name: 0.0 for name in feature_names()}
        digest_xor = 0
        digest_sum = 0
        split_queries: set[tuple[str, str]] = set()
        refs_by_query: dict[tuple[str, str], set[str]] = {}
        query_gt: dict[tuple[str, str], str | None] = {}
        query_positives: dict[tuple[str, str], int] = {}
        columns = [
            "arxiv_id", "partition", "citation_key",
            "ref_arxiv_id", "groundtruth_arxiv_id", "label",
        ] + feature_names()
        for batch in pq.ParquetFile(path).iter_batches(
            batch_size=batch_size, columns=columns
        ):
            data = batch.to_pydict()
            for name in feature_names():
                part_feature_sums[name] += float(
                    batch.column(name).to_numpy(zero_copy_only=False).sum()
                )
            for row_idx, (pid, partition, key, ref_id, gt, label) in enumerate(zip(
                data["arxiv_id"],
                data["partition"],
                data["citation_key"],
                data["ref_arxiv_id"],
                data["groundtruth_arxiv_id"],
                data["label"],
            )):
                rows += 1
                pid = str(pid or "").strip()
                partition = str(partition or "").strip()
                key = str(key or "").strip()
                ref_norm = _norm(ref_id)
                gt_norm = _norm(gt)

                if partition != split:
                    add_error(
                        f"{split}: partition sai: {pid}/{key}={partition!r}"
                    )
                pub_splits.setdefault(pid, set()).add(split)

                if pid not in bib_keys:
                    add_error(f"{split}: arxiv_id không có BibTeX: {pid}")
                elif key not in bib_keys[pid]:
                    add_error(f"{split}: citation_key lạ: {pid}/{key}")
                if pid not in ref_ids:
                    add_error(f"{split}: paper không có references arXiv: {pid}")
                elif ref_norm not in ref_ids[pid]:
                    add_error(
                        f"{split}: ref ngoài pool: {pid}/{key}/{ref_norm}"
                    )

                if int(label) not in (0, 1):
                    add_error(f"{split}: label không nhị phân: {pid}/{key}")
                elif int(label) == 1:
                    positives += 1
                    if gt_norm != ref_norm:
                        add_error(
                            f"{split}: positive GT != ref: {pid}/{key}"
                        )
                elif gt_norm is not None and gt_norm == ref_norm:
                    add_error(
                        f"{split}: negative nhưng GT == ref: {pid}/{key}"
                    )

                query = (pid, key)
                split_queries.add(query)
                seen_queries.add(query)
                seen_gt[query] = gt_norm
                if int(label) == 1:
                    seen_positives[query] = seen_positives.get(query, 0) + 1
                if query in query_gt and query_gt[query] != gt_norm:
                    add_error(f"{split}: GT không nhất quán trong query: {pid}/{key}")
                query_gt[query] = gt_norm
                if int(label) == 1:
                    if gt_norm is None:
                        add_error(f"{split}: positive thiếu GT: {pid}/{key}")
                    query_positives[query] = query_positives.get(query, 0) + 1
                    if query_positives[query] > 1:
                        add_error(f"{split}: query có >1 positive: {pid}/{key}")
                if exact_digest:
                    feats = tuple(data[name][row_idx] for name in feature_names())
                    row_hash = _row_hash(
                        (pid, partition, key, ref_norm, gt_norm, int(label)) + feats
                    )
                    digest_xor ^= row_hash
                    digest_sum = (digest_sum + row_hash) & ((1 << 256) - 1)
                refs = refs_by_query.setdefault(query, set())
                if ref_norm is not None and ref_norm in refs:
                    add_error(
                        f"{split}: candidate trùng: {pid}/{key}/{ref_norm}"
                    )
                if ref_norm is not None:
                    refs.add(ref_norm)

        missing_candidates = 0
        wrong_candidates = 0
        for (pid, key), refs in refs_by_query.items():
            expected = ref_ids.get(pid, set())
            if refs != expected:
                missing_candidates += len(expected - refs)
                wrong_candidates += len(refs - expected)
                add_error(
                    f"{split}: candidate set sai cho {pid}/{key}: "
                    f"missing={len(expected - refs)}, extra={len(refs - expected)}"
                )
            gt = query_gt.get((pid, key))
            pos = query_positives.get((pid, key), 0)
            if gt is not None and gt in expected and pos != 1:
                add_error(
                    f"{split}: query GT trong pool nhưng pos={pos}: {pid}/{key}"
                )
            if (gt is None or gt not in expected) and pos != 0:
                add_error(
                    f"{split}: query không có GT trong pool nhưng pos={pos}: {pid}/{key}"
                )

        total_rows += rows
        total_positives += positives
        split_digests[split] = (digest_xor, digest_sum)
        for name, value in part_feature_sums.items():
            split_feature_sums[name] += value
        report["splits"][split] = {
            "rows": rows,
            "positives": positives,
            "queries": len(split_queries),
            "queries_with_missing_candidates": missing_candidates,
            "queries_with_wrong_candidates": wrong_candidates,
            "digest": [digest_xor, digest_sum] if exact_digest else None,
        }

    multi_split = {
        pid: sorted(splits)
        for pid, splits in pub_splits.items()
        if len(splits) > 1
    }
    if multi_split:
        add_error(f"Publication xuất hiện ở nhiều split: {multi_split}")

    dataset_pairs = prepared_dir / "dataset_pairs.parquet"
    if dataset_pairs.is_file():
        ds_rows = 0
        ds_pos = 0
        ds_features = {name: 0.0 for name in feature_names()}
        ds_digest_xor = 0
        ds_digest_sum = 0
        ds_columns = [
            "arxiv_id", "partition", "citation_key",
            "ref_arxiv_id", "groundtruth_arxiv_id", "label",
        ] + feature_names()
        for batch in pq.ParquetFile(dataset_pairs).iter_batches(
            batch_size=batch_size, columns=ds_columns
        ):
            ds_rows += batch.num_rows
            data = batch.to_pydict()
            ds_pos += sum(int(v or 0) for v in data["label"])
            for name in feature_names():
                ds_features[name] += float(
                    batch.column(name).to_numpy(zero_copy_only=False).sum()
                )
            if exact_digest:
                for row_idx, (pid, partition, key, ref_id, gt, label) in enumerate(zip(
                    data["arxiv_id"], data["partition"], data["citation_key"],
                    data["ref_arxiv_id"], data["groundtruth_arxiv_id"],
                    data["label"],
                )):
                    feats = tuple(data[name][row_idx] for name in feature_names())
                    row_hash = _row_hash(
                        (str(pid).strip(), str(partition).strip(),
                         str(key).strip(), _norm(ref_id), _norm(gt), int(label))
                        + feats
                    )
                    ds_digest_xor ^= row_hash
                    ds_digest_sum = (ds_digest_sum + row_hash) & ((1 << 256) - 1)
        if ds_rows != total_rows:
            add_error(
                f"dataset_pairs rows != union splits: {ds_rows} != {total_rows}"
            )
        if ds_pos != total_positives:
            add_error(
                f"dataset_pairs positives != union splits: "
                f"{ds_pos} != {total_positives}"
            )
        for name, value in split_feature_sums.items():
            if abs(value - ds_features.get(name, 0.0)) > 1e-6:
                add_error(f"dataset_pairs feature sum lệch split: {name}")
        if exact_digest:
            union_xor = 0
            union_sum = 0
            for xor_value, sum_value in split_digests.values():
                union_xor ^= xor_value
                union_sum = (union_sum + sum_value) & ((1 << 256) - 1)
            if (ds_digest_xor, ds_digest_sum) != (union_xor, union_sum):
                add_error("dataset_pairs digest không khớp union splits")
        report["dataset_pairs"] = {
            "rows": ds_rows, "positives": ds_pos,
            "feature_sums": ds_features,
        }

    if labels_dir is not None:
        from src.m3_matching.labelling import load_labels

        labels = load_labels(labels_dir)
        expected_queries: set[tuple[str, str]] = set()
        label_gt: dict[tuple[str, str], str | None] = {}
        for pid, rows in labels.items():
            if pid not in ref_ids:
                # Paper không có candidate pool: prepare chủ động loại.
                continue
            for row in rows:
                status = str(
                    row.get("label_status") or row.get("review_status") or ""
                ).strip().lower()
                gt = str(row.get("groundtruth_arxiv_id") or "").strip()
                if status in {"match", "confirmed_match", "no_match",
                              "confirmed_no_match", "auto_no_match"} or (
                    not status and gt
                ):
                    query = (
                        str(pid), str(row.get("citation_key") or "").strip()
                    )
                    expected_queries.add(query)
                    label_gt[query] = _norm(gt)
        missing_queries = expected_queries - seen_queries
        if missing_queries:
            add_error(
                f"Thiếu query đã label khỏi snapshot: {sorted(missing_queries)[:20]}"
            )
        extra_queries = {
            query for query in seen_queries
            if query[0] in labels and query not in expected_queries
        }
        if extra_queries:
            add_error(
                "Snapshot có query không có nhãn eligible (unknown/orphan): "
                f"{sorted(extra_queries)[:20]}"
            )
        snapshot_papers = {query[0] for query in seen_queries}
        unlabelled_papers = sorted(
            pid for pid in snapshot_papers if pid not in labels
        )
        if unlabelled_papers:
            add_error(
                "Snapshot có publication không có label gốc: "
                f"{unlabelled_papers[:20]}"
            )
        for query, gt in label_gt.items():
            if query in seen_gt and seen_gt[query] != gt:
                add_error(
                    f"GT snapshot khác GT label gốc: {query[0]}/{query[1]}"
                )
            pool = ref_ids.get(query[0], set())
            expected_pos = 1 if gt in pool else 0
            if query in seen_positives and seen_positives[query] != expected_pos:
                add_error(
                    f"Positive count không khớp label gốc: {query[0]}/{query[1]}"
                )
        report["label_queries_expected"] = len(expected_queries)
        report["label_queries_missing"] = len(missing_queries)

    manifest_path = prepared_dir / "manifest.json"
    if verify_manifest:
        if not manifest_path.is_file():
            add_error(f"Thiếu manifest.json: {manifest_path}")
        else:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            expected_hashes = manifest.get("output_sha256") or {}
            required_names = {
                "dataset_pairs.parquet", "train_pairs.parquet",
                "valid_pairs.parquet", "test_pairs.parquet",
                "unknown.parquet", "auto_abstentions.parquet",
                "dataset_report.json", "schema.json", "partition_map.json",
            }
            manifest_ok = True
            if manifest.get("completion") is not True:
                add_error("Manifest thiếu completion=true")
                manifest_ok = False
            if not expected_hashes:
                add_error("Manifest output_sha256 rỗng")
                manifest_ok = False
            missing = sorted(required_names - set(expected_hashes))
            if missing:
                add_error(f"Manifest thiếu hash file bắt buộc: {missing}")
                manifest_ok = False
            actual_hashes = {
                item.relative_to(prepared_dir).as_posix(): _file_sha256(item)
                for item in sorted(prepared_dir.rglob("*"))
                if item.is_file()
                and item.relative_to(prepared_dir).as_posix() != "manifest.json"
            }
            for name, expected in expected_hashes.items():
                if name == "manifest.json":
                    continue
                if actual_hashes.get(name) != expected:
                    add_error(f"Hash lệch manifest: {name}")
                    manifest_ok = False
            for name, expected in (manifest.get("input_sha256") or {}).items():
                if name == "elements_zip":
                    continue
                path = Path(tables_dir) / name
                if path.is_file() and _file_sha256(path) != expected:
                    add_error(f"Hash nguồn lệch manifest: {name}")
                    manifest_ok = False
            if labels_dir is not None:
                from src.m3_matching.prepare_dataset import _label_hashes
                if manifest.get("labels_sha256_after") != _label_hashes(labels_dir):
                    add_error("Labels hiện tại khác labels_sha256_after trong manifest")
                    manifest_ok = False
            source_manifest = prepared_dir / "source" / "manifest.json"
            if source_manifest.is_file():
                try:
                    source_data = json.loads(
                        source_manifest.read_text(encoding="utf-8")
                    )
                except (OSError, ValueError):
                    source_data = {}
                source_files = source_data.get("files") or {}
                source_ok = True
                for name, expected in source_files.items():
                    path = prepared_dir / "source" / name
                    if not path.is_file() or _file_sha256(path) != expected:
                        add_error(f"Source archive lệch hash: {name}")
                        source_ok = False
                        manifest_ok = False
                archived_labels = {
                    name: value for name, value in source_files.items()
                    if name.startswith("labels/")
                }
                if archived_labels and archived_labels != (
                    manifest.get("labels_sha256_after") or {}
                ):
                    add_error(
                        "Bytes labels trong snapshot khác labels_sha256_after"
                    )
                    source_ok = False
                    manifest_ok = False
                report["source_verified"] = source_ok
            report["manifest_verified"] = manifest_ok

    if report["n_errors"]:
        report["status"] = "FAIL"
    return report


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
    )
    parser = argparse.ArgumentParser(description="Audit độc lập snapshot M3")
    parser.add_argument("--prepared-dir", type=Path, required=True)
    parser.add_argument("--tables-dir", type=Path, required=True)
    parser.add_argument("--labels-dir", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()

    report = audit_prepared_snapshot(
        args.prepared_dir, args.tables_dir, labels_dir=args.labels_dir
    )
    if args.report is not None:
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
