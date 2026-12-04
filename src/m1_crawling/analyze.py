
"""
Thống kê corpus M1 cho Jupyter Book
(figure/table generate lúc compile, không screenshot).

Đề yêu cầu tối thiểu:
- số paper crawl thành công, overall success rate
- average paper size bytes trước/sau khi bỏ figure
- average references / paper, success rate crawl reference metadata
- runtime: time / paper, average, total discovery time
- memory: peak RAM, average RAM, max disk, final output size
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from src.common import config
from src.common.io import load_assigned_ids, read_jsonl
from src.common.metrics import directory_size_bytes


def _assigned_count() -> Optional[int]:
    path = Path(config.ASSIGNED_IDS_FILE)

    if not path.exists():
        return None

    try:
        return len(load_assigned_ids(path))
    except (OSError, ValueError):
        return None


def _read_json_dict(path: Path) -> dict[str, Any]:
    """Đọc JSON an toàn, chỉ chấp nhận dictionary."""

    try:
        payload = json.loads(
            path.read_text(encoding="utf-8")
        )

        if isinstance(payload, dict):
            return payload

    except (OSError, ValueError):
        pass

    return {}


def corpus_stats(
    working_dir: Path | None = None
) -> dict[str, Any]:
    """
    Duyệt data/working và thống kê corpus M1.

    Ưu tiên status.json theo schema crawler hiện tại.
    Hỗ trợ metadata.json của schema cũ.

    Phân biệt version có source, version rỗng,
    version lỗi kỹ thuật và version chưa xác định.
    """

    root = (
        Path(working_dir)
        if working_dir is not None
        else Path(config.WORKING_DIR)
    )

    n_resolved = 0
    n_successful_papers = 0
    n_versions = 0

    n_empty_versions = 0
    n_error_versions = 0
    n_unknown_versions = 0
    n_tex_versions = 0
    n_tex_files = 0

    bytes_archives = 0
    bytes_extracted = 0

    n_s2_refs = 0
    n_s2_with_arxiv = 0
    papers_with_s2_file = 0
    papers_with_arxiv_refs = 0

    if root.is_dir():
        for folder in sorted(root.iterdir()):

            if not folder.is_dir():
                continue

            if not (folder / "paper.json").exists():
                continue

            n_resolved += 1
            paper_has_source = False

            for version_dir in sorted(folder.glob("v*")):

                if not version_dir.is_dir():
                    continue

                if not version_dir.name[1:].isdigit():
                    continue

                n_versions += 1

                metadata_path = version_dir / "metadata.json"
                status_path = version_dir / "status.json"
                empty_path = version_dir / "empty.json"
                sources = version_dir / "sources"

                # Hỗ trợ schema cũ.
                metadata = _read_json_dict(metadata_path)

                # Ưu tiên schema crawler hiện tại.
                status_record = _read_json_dict(status_path)

                payload = {
                    **metadata,
                    **status_record,
                }

                # Thống kê kích thước archive gốc.
                bytes_archives += int(
                    payload.get("archive_bytes") or 0
                )

                # Schema mới: filtered_bytes.
                # Schema cũ: extracted_bytes.
                extracted_bytes = payload.get(
                    "filtered_bytes"
                )

                if extracted_bytes is None:
                    extracted_bytes = payload.get(
                        "extracted_bytes"
                    )

                # Schema mới: file_count.
                # Schema cũ: n_files.
                file_count = payload.get("file_count")

                if file_count is None:
                    file_count = payload.get("n_files")

                status = str(
                    payload.get("status") or ""
                ).strip().lower()

                source_files = []

                # Kiểm tra source thực tế khi thiếu
                # thông tin trạng thái hoặc kích thước.
                if sources.is_dir() and (
                    not status
                    or extracted_bytes is None
                    or file_count is None
                ):
                    source_files = [
                        p for p in sources.rglob("*")
                        if p.is_file()
                        and p.suffix.lower()
                        in {".tex", ".bib", ".bbl"}
                    ]

                if extracted_bytes is None:
                    extracted_bytes = sum(
                        p.stat().st_size
                        for p in source_files
                    )

                if file_count is None:
                    file_count = len(source_files)

                bytes_extracted += int(
                    extracted_bytes or 0
                )

                # Phân loại version theo trạng thái.
                if status == "ok":

                    n_tex_versions += 1
                    n_tex_files += int(file_count or 0)
                    paper_has_source = True

                elif status in ("no_tex", "empty"):

                    n_empty_versions += 1

                elif status in (
                    "error",
                    "failed",
                    "not_found",
                ):

                    n_error_versions += 1

                elif empty_path.exists():

                    n_empty_versions += 1

                elif not status and source_files:

                    n_tex_versions += 1
                    n_tex_files += int(file_count or 0)
                    paper_has_source = True

                else:

                    n_unknown_versions += 1

            # Paper thành công khi có ít nhất
            # một version chứa source hợp lệ.
            if paper_has_source:
                n_successful_papers += 1

            # Thống kê references Semantic Scholar.
            refs_path = folder / "references_s2.json"

            if refs_path.exists():

                try:
                    # Hỗ trợ JSON array và JSON object.
                    raw = json.loads(
                        refs_path.read_text(encoding="utf-8")
                    )

                    if isinstance(raw, list):
                        records = raw

                    elif isinstance(raw, dict):
                        records = raw.get("references", [])

                        if not isinstance(records, list):
                            records = []

                    else:
                        records = []

                except (OSError, ValueError):

                    # Hỗ trợ dữ liệu JSONL cũ.
                    try:
                        records = list(read_jsonl(refs_path))
                    except (OSError, ValueError):
                        records = []

                papers_with_s2_file += 1

                records = [
                    record for record in records
                    if isinstance(record, dict)
                ]

                n_s2_refs += len(records)

                with_arxiv = sum(
                    1 for record in records
                    if record.get("ref_arxiv_id")
                )

                n_s2_with_arxiv += with_arxiv

                if with_arxiv:
                    papers_with_arxiv_refs += 1

    n_assigned = _assigned_count()

    if n_assigned is None:
        n_assigned = n_resolved

    metadata_success_rate = (
        n_resolved / n_assigned
        if n_assigned else 0.0
    )

    source_success_rate = (
        n_successful_papers / n_assigned
        if n_assigned else 0.0
    )

    total_refs_coverage = (
        papers_with_s2_file / n_resolved
        if n_resolved else 0.0
    )

    return {
        "n_assigned": n_assigned,
        "n_resolved": n_resolved,
        "n_successful_papers": n_successful_papers,

        # Giữ ý nghĩa trường cũ để tương thích.
        "success_rate": round(
            metadata_success_rate, 4
        ),

        # Phân biệt metadata và source coverage.
        "metadata_success_rate": round(
            metadata_success_rate, 4
        ),
        "source_success_rate": round(
            source_success_rate, 4
        ),

        "n_versions": n_versions,
        "n_empty_versions": n_empty_versions,
        "n_error_versions": n_error_versions,
        "n_unknown_versions": n_unknown_versions,
        "n_tex_versions": n_tex_versions,
        "n_tex_files": n_tex_files,

        "bytes_archives": bytes_archives,
        "bytes_extracted": bytes_extracted,

        "avg_archive_bytes": (
            round(bytes_archives / n_versions, 1)
            if n_versions else 0.0
        ),

        "avg_extracted_bytes": (
            round(bytes_extracted / n_versions, 1)
            if n_versions else 0.0
        ),

        "n_s2_refs": n_s2_refs,
        "n_s2_with_arxiv": n_s2_with_arxiv,
        "n_s2_without_arxiv": (
            n_s2_refs - n_s2_with_arxiv
        ),

        "s2_arxiv_ratio": (
            round(n_s2_with_arxiv / n_s2_refs, 4)
            if n_s2_refs else 0.0
        ),

        # Coverage của file references,
        # không phải tỷ lệ API trả HTTP 200.
        "s2_coverage_rate": round(
            total_refs_coverage, 4
        ),

        "papers_with_s2_file": papers_with_s2_file,
        "papers_with_arxiv_refs": papers_with_arxiv_refs,

        "avg_refs_per_paper": (
            round(n_s2_refs / n_resolved, 2)
            if n_resolved else 0.0
        ),

        "avg_arxiv_refs_per_paper": (
            round(n_s2_with_arxiv / n_resolved, 2)
            if n_resolved else 0.0
        ),

        "working_dir": str(root),

        "disk_working_bytes": directory_size_bytes(
            str(root)
        ),
    }


def write_metrics(
    payload: dict[str, Any],
    path: Path | None = None
) -> Path:
    """
    Ghi data/tables/metrics_m1.json
    để Jupyter Book đọc khi compile.

    Merge lên file hiện có để giữ lại
    runtime metrics từ track_run.
    """

    from src.common.io import read_json, write_json

    out = (
        Path(path)
        if path is not None
        else Path(config.TABLES_DIR) / "metrics_m1.json"
    )

    merged: dict[str, Any] = {}

    if out.exists():
        try:
            existing = read_json(out)

            if isinstance(existing, dict):
                merged.update(existing)

        except (OSError, ValueError):
            pass

    merged.update(payload)

    out.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    write_json(out, merged)

    return out
