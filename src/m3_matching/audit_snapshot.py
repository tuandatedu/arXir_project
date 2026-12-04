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
import json
import logging
from pathlib import Path
from typing import Any

from src.common.ids import normalize_arxiv_id
from src.common.io import read_json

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


def audit_prepared_snapshot(
    prepared_dir: Path,
    tables_dir: Path,
    batch_size: int = 200_000,
    max_errors: int = 20,
) -> dict[str, Any]:
    import pyarrow.parquet as pq

    prepared_dir = Path(prepared_dir)
    bib_keys, ref_ids = _load_pools(tables_dir)
    report: dict[str, Any] = {
        "prepared_dir": str(prepared_dir),
        "tables_dir": str(tables_dir),
        "splits": {},
        "errors": [],
        "status": "PASS",
    }
    errors: list[str] = report["errors"]

    def add_error(message: str) -> None:
        if len(errors) < max_errors:
            errors.append(message)

    for split in ("train", "valid", "test"):
        path = prepared_dir / f"{split}_pairs.parquet"
        if not path.is_file():
            add_error(f"Thiếu file: {path}")
            continue

        rows = 0
        positives = 0
        pairs_per_query: dict[tuple[str, str], int] = {}
        columns = [
            "arxiv_id", "partition", "citation_key",
            "ref_arxiv_id", "groundtruth_arxiv_id", "label",
        ]
        for batch in pq.ParquetFile(path).iter_batches(
            batch_size=batch_size, columns=columns
        ):
            data = batch.to_pydict()
            for pid, key, ref_id, gt, label in zip(
                data["arxiv_id"],
                data["citation_key"],
                data["ref_arxiv_id"],
                data["groundtruth_arxiv_id"],
                data["label"],
            ):
                rows += 1
                pid = str(pid or "").strip()
                key = str(key or "").strip()
                ref_norm = _norm(ref_id)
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
                if int(label) == 1:
                    positives += 1
                    if _norm(gt) != ref_norm:
                        add_error(
                            f"{split}: positive GT != ref: {pid}/{key}"
                        )
                pairs_per_query[(pid, key)] = pairs_per_query.get((pid, key), 0) + 1

        missing_candidates = 0
        for (pid, key), count in pairs_per_query.items():
            expected = len(ref_ids.get(pid, set()))
            if count != expected:
                missing_candidates += 1
                add_error(
                    f"{split}: candidate không đủ cho {pid}/{key}: "
                    f"{count}/{expected}"
                )

        report["splits"][split] = {
            "rows": rows,
            "positives": positives,
            "queries": len(pairs_per_query),
            "queries_with_missing_candidates": missing_candidates,
        }

    if errors:
        report["status"] = "FAIL"
    return report


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
    )
    parser = argparse.ArgumentParser(description="Audit độc lập snapshot M3")
    parser.add_argument("--prepared-dir", type=Path, required=True)
    parser.add_argument("--tables-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()

    report = audit_prepared_snapshot(args.prepared_dir, args.tables_dir)
    if args.report is not None:
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
