"""
Script thực thi trọn gói: Chuẩn bị dữ liệu cho Milestone 3.

Thực hiện toàn bộ 6 bước:
1. Đọc và chuẩn hóa dữ liệu từ bibtex.json và references.json (hoặc .jsonl).
2. Kiểm tra các nhãn thủ công (data/labels/manual/*.json) của nhóm.
3. Chạy gán nhãn tự động cho ≥ 10% các bài báo còn lại (ngoài nhóm manual).
4. Kiểm tra toàn bộ hạn mức (quota) theo quy định của thầy.
5. Chia tập train / valid / test theo publication (hỗ trợ nhóm k thành viên).
6. Tạo ma trận cặp ứng viên kèm 14 đặc trưng và nhãn 0/1, xuất ra Parquet.

Cách dùng:
  python -m src.m3_matching.prepare_dataset
  python -m src.m3_matching.prepare_dataset --k 2 --seed 42
  python -m src.m3_matching.prepare_dataset --demo  (nếu chưa có dữ liệu M1/M2)
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from src.common.config import DATA_DIR, TABLES_DIR
from src.common.io import read_json, read_jsonl, write_json
from src.m3_matching.dataset import generate_training_dataset
from src.m3_matching.features import feature_names
from src.m3_matching.labelling import (
    auto_label_publication,
    load_labels,
    save_labels,
    validate_label_quota,
)
from src.m3_matching.split import split_publications
from src.common.ids import normalize_arxiv_id

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
LOG = logging.getLogger(__name__)

# Chỉ các trạng thái này mới chứng minh query không có candidate đúng.
_NO_MATCH_STATUSES = {"no_match", "confirmed_no_match", "negative"}
_AUTO_NO_MATCH_STATUSES = {"auto_no_match"}


def _normalize_optional_id(value: Any) -> str | None:
    """Chuẩn hóa arXiv ID tùy chọn để so khớp GT với candidate pool."""
    if value is None or not str(value).strip():
        return None
    try:
        return normalize_arxiv_id(str(value))
    except ValueError:
        return str(value).strip()


def _empty_query_bucket() -> dict[str, int]:
    """Một nhóm thống kê query, các nhóm con loại trừ nhau."""
    return {
        "total": 0,
        "match": 0,
        "no_match": 0,
        "auto_no_match": 0,
        "unknown": 0,
        "gt_outside_candidate_pool": 0,
        "queries_with_pairs": 0,
        "queries_without_pairs": 0,
    }


def _sum_query_buckets(buckets: list[dict[str, int]]) -> dict[str, int]:
    total = _empty_query_bucket()
    for bucket in buckets:
        for name in total:
            total[name] += int(bucket.get(name, 0))
    return total


def build_query_stats(
    labels: dict[str, list[dict[str, Any]]],
    partition_map: dict[str, str],
    refs_by_paper: dict[str, list[dict[str, Any]]],
    pair_query_keys: set[tuple[str, str]],
) -> tuple[dict[str, dict[str, dict[str, int]]], list[dict[str, Any]]]:
    """
    Thống kê query theo source (manual/automatic) và partition.

    ``match``, ``no_match``, ``auto_no_match``, ``unknown``,
    ``gt_outside_candidate_pool`` là năm nhóm loại trừ nhau.
    ``gt_outside_candidate_pool`` KHÔNG cộng vào ``match`` để Candidate Coverage
    có thể tính riêng.
    """
    breakdown: dict[str, dict[str, dict[str, int]]] = {}
    gt_outside: list[dict[str, Any]] = []

    for pid, rows in labels.items():
        available_ids = {
            _normalize_optional_id(r.get("ref_arxiv_id"))
            for r in refs_by_paper.get(pid, [])
        }
        available_ids.discard(None)
        source = (
            "manual"
            if any(str(r.get("source", "")).lower() == "manual" for r in rows)
            else "automatic"
        )
        partition = partition_map.get(pid, "unassigned")
        bucket = breakdown.setdefault(source, {}).setdefault(
            partition, _empty_query_bucket()
        )

        for row in rows:
            gt = _normalize_optional_id(row.get("groundtruth_arxiv_id"))
            status = str(
                row.get("label_status")
                or row.get("review_status")
                or ("match" if gt else "unknown")
            ).lower()
            key = (str(pid), str(row.get("citation_key") or "").strip())
            has_pairs = key in pair_query_keys

            bucket["total"] += 1
            bucket["queries_with_pairs" if has_pairs else "queries_without_pairs"] += 1

            if gt and gt not in available_ids:
                bucket["gt_outside_candidate_pool"] += 1
                gt_outside.append({
                    "arxiv_id": pid,
                    "citation_key": row.get("citation_key"),
                    "groundtruth_arxiv_id": gt,
                    "source": source,
                    "partition": partition,
                })
            elif gt:
                bucket["match"] += 1
            elif status in _AUTO_NO_MATCH_STATUSES:
                bucket["auto_no_match"] += 1
            elif status in _NO_MATCH_STATUSES:
                bucket["no_match"] += 1
            else:
                # Auto null và Manual blank chưa xác nhận đều là unknown.
                bucket["unknown"] += 1

    return breakdown, gt_outside


def _configure_utf8_stdout() -> None:
    """Windows console mặc định cp1258 không in được tiếng Việt; ép UTF-8 khi có thể."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):  # pragma: no cover - môi trường không hỗ trợ
            pass


def create_demo_data_if_missing(tables_dir: Path, labels_dir: Path, k: int = 1) -> None:
    """Tạo dữ liệu mẫu phục vụ test thử nghiệm nếu chưa có dữ liệu crawl M1/M2."""
    tables_dir.mkdir(parents=True, exist_ok=True)
    labels_dir.mkdir(parents=True, exist_ok=True)

    bib_file = tables_dir / "bibtex.json"
    ref_file = tables_dir / "references.json"

    if bib_file.exists() and ref_file.exists():
        return

    LOG.info("Chưa có data/tables/bibtex.json. Đang khởi tạo dữ liệu mẫu (demo) để kiểm thử...")

    bib_rows = []
    ref_rows = []

    # Tạo tối thiểu 5*k bài manual + 5 bài auto
    n_manual = 5 * k
    n_auto = 4 * k
    total_papers = n_manual + n_auto

    for p_idx in range(1, total_papers + 1):
        pid = f"2401.{p_idx:05d}"
        is_manual = p_idx <= n_manual
        n_entries = 22 if is_manual else 15

        # Tạo bib entries
        for e_idx in range(1, n_entries + 1):
            ckey = f"cite_{p_idx}_{e_idx}"
            title = f"Research on Artificial Intelligence Method {e_idx} for Paper {p_idx}"
            year = 2018 + (e_idx % 6)
            bib_rows.append({
                "arxiv_id": pid,
                "citation_key": ckey,
                "entry_type": "article",
                "title": title,
                "authors": [f"Nguyen, A.", f"Tran, B."],
                "year": year,
                "doi": f"10.1000/demo.{p_idx}.{e_idx}",
            })

            # 70% có ref tương ứng trong crawled references
            if e_idx <= int(n_entries * 0.7):
                ref_rows.append({
                    "arxiv_id": pid,
                    "ref_arxiv_id": f"ref_{p_idx}_{e_idx:03d}",
                    "ref_title": title,
                    "ref_authors": ["Nguyen, A.", "Tran, B."],
                    "ref_submission_date": f"{year}-05-01",
                    "ref_s2_id": f"s2_{p_idx}_{e_idx}",
                    "doi": f"10.1000/demo.{p_idx}.{e_idx}",
                })

        # Thêm 5 ref rác (không ai cite)
        for r_idx in range(1, 6):
            ref_rows.append({
                "arxiv_id": pid,
                "ref_arxiv_id": f"dummy_{p_idx}_{r_idx}",
                "ref_title": f"Unrelated Study {r_idx}",
                "ref_authors": ["Le, C."],
                "ref_submission_date": "2015-01-01",
                "ref_s2_id": f"dummy_s2_{p_idx}_{r_idx}",
            })

        # Tạo file nhãn manual cho các bài manual
        if is_manual:
            manual_labels = []
            for e_idx in range(1, n_entries + 1):
                ckey = f"cite_{p_idx}_{e_idx}"
                gt = f"ref_{p_idx}_{e_idx:03d}" if e_idx <= int(n_entries * 0.7) else None
                manual_labels.append({
                    "citation_key": ckey,
                    "groundtruth_arxiv_id": gt,
                    "label_status": "match" if gt else "no_match",
                    "review_status": "match" if gt else "no_match",
                    "source": "manual",
                })
            save_labels(pid, manual_labels, labels_dir)

    write_json(bib_file, bib_rows)
    write_json(ref_file, ref_rows)
    LOG.info("Đã tạo dữ liệu mẫu với %d bài báo, sẵn sàng chạy pipeline!", total_papers)


def _iter_elements_from_zip(zip_path: Path):
    """Stream elements.jsonl trong ZIP M2 theo từng dòng (không giữ list)."""
    if not zip_path.exists():
        return
    with zipfile.ZipFile(zip_path) as zf:
        members = [n for n in zf.namelist() if Path(n).name == "elements.jsonl"]
        if not members:
            return
        with zf.open(members[0]) as fh:
            for line in io.TextIOWrapper(fh, encoding="utf-8-sig"):
                if line.strip():
                    yield json.loads(line)


def _sha256(path: Path) -> str:
    """SHA-256 của một file (đọc theo chunk để không tốn RAM)."""
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_id() -> str:
    """ID duy nhất cho mỗi lần chạy (tránh va tên staging/backup)."""
    return (
        f"{time.strftime('%Y%m%dT%H%M%S')}-{os.getpid()}-"
        f"{uuid.uuid4().hex[:8]}"
    )


def _output_hashes(root: Path) -> dict[str, str]:
    """SHA-256 của mọi file trong một thư mục, key theo đường dẫn tương đối."""
    root = Path(root)
    return {
        item.relative_to(root).as_posix(): _sha256(item)
        for item in sorted(root.rglob("*"))
        if item.is_file()
    }


def _commit_auto_labels(
    staging_dir: Path, labels_dir: Path
) -> tuple[Path | None, bool]:
    """Commit automatic từ staging sang labels_dir.

    Trả ``(backup, had_automatic)`` để rollback đúng cả trường hợp trước đó
    chưa hề có thư mục ``automatic`` (khi đó rollback phải xóa thư mục mới).
    """
    src = Path(staging_dir) / "automatic"
    dest = Path(labels_dir) / "automatic"
    had_automatic = dest.exists()
    if not src.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
        return None, had_automatic
    dest.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if had_automatic:
        backup = dest.with_name(f"{dest.name}.bak-{_run_id()}")
        os.replace(dest, backup)
    try:
        os.replace(src, dest)
    except Exception:
        if backup is not None and not dest.exists():
            os.replace(backup, dest)
        raise
    shutil.rmtree(staging_dir, ignore_errors=True)
    return backup, had_automatic


def _restore_auto_labels(
    backup: Path | None,
    labels_dir: Path,
    had_automatic: bool = True,
) -> None:
    """Khôi phục trạng thái automatic trước commit (kể cả lần commit đầu)."""
    dest = Path(labels_dir) / "automatic"
    if backup is not None and Path(backup).exists():
        if dest.exists():
            shutil.rmtree(dest)
        os.replace(backup, dest)
    elif not had_automatic and dest.exists():
        # Trước commit chưa có automatic -> rollback là xóa thư mục vừa tạo.
        shutil.rmtree(dest)


def _commit_journal_path(labels_dir: Path) -> Path:
    return Path(labels_dir).parent / f"{Path(labels_dir).name}.commit-journal.json"


def _write_commit_journal(
    labels_dir: Path,
    snapshot_dir: Path,
    labels_staging: Path,
    labels_sha256_after: dict[str, str],
    run_id: str | None = None,
) -> None:
    write_json(
        _commit_journal_path(labels_dir),
        {
            "run_id": run_id or _run_id(),
            "snapshot_dir": str(snapshot_dir),
            "labels_staging": str(labels_staging),
            "labels_sha256_after": labels_sha256_after,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
    )


def _recover_labels_journal(labels_dir: Path) -> None:
    """Hoàn tất/rollback commit labels nếu run trước crash giữa publish và commit."""
    journal = _commit_journal_path(labels_dir)
    if not journal.is_file():
        return
    data = read_json(journal)
    snapshot_raw = str(data.get("snapshot_dir") or "").strip()
    staging_raw = str(data.get("labels_staging") or "").strip()
    if not snapshot_raw or not staging_raw:
        raise RuntimeError(
            f"Journal labels hỏng (thiếu snapshot/staging path): {journal}"
        )
    snapshot = Path(snapshot_raw)
    staging = Path(staging_raw)
    if staging.resolve() == Path(labels_dir).resolve():
        raise RuntimeError(f"Journal labels trỏ staging trùng labels_dir: {journal}")
    expected = data.get("labels_sha256_after") or {}
    journal_run = str(data.get("run_id") or "")
    manifest_path = snapshot / "manifest.json"
    manifest: dict[str, object] = {}
    if manifest_path.is_file():
        try:
            manifest = read_json(manifest_path)
        except (OSError, ValueError):
            manifest = {}
    manifest_run = str(manifest.get("run_id") or "")
    # Chỉ commit khi snapshot đã publish ĐÚNG run này. Nếu overwrite bị ngắt
    # trước publish, manifest cũ vẫn tồn tại với run_id khác -> phải rollback,
    # không được trộn nhãn mới vào snapshot cũ.
    snapshot_matches = (
        bool(journal_run)
        and manifest.get("completion") is True
        and manifest_run == journal_run
        and (not expected or manifest.get("labels_sha256_after") == expected)
    )
    if snapshot_matches:
        backup = None
        had_automatic = True
        if staging.exists():
            backup, had_automatic = _commit_auto_labels(staging, labels_dir)
        if expected and _label_hashes(labels_dir) != expected:
            _restore_auto_labels(backup, labels_dir, had_automatic)
            raise RuntimeError(
                "Recovery labels journal: hash không khớp; cần xử lý thủ công: "
                f"{journal}"
            )
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        LOG.warning("Đã recovery commit labels từ journal %s", journal)
    else:
        shutil.rmtree(staging, ignore_errors=True)
        LOG.warning(
            "Đã hủy labels staging vì snapshot không khớp run/completion/hash: %s",
            journal,
        )
    journal.unlink(missing_ok=True)


def _combined_label_hashes(
    labels_dir: Path, auto_staging: Path | None
) -> dict[str, str]:
    """Hash toàn bộ labels: manual + automatic (staging nếu có)."""
    hashes = _label_hashes(labels_dir)
    if auto_staging is None:
        return hashes
    hashes = {
        key: value
        for key, value in hashes.items()
        if not key.startswith("labels/automatic/")
    }
    hashes.update(_label_hashes(auto_staging))
    return hashes


def _label_hashes(labels_dir: Path) -> dict[str, str]:
    """SHA-256 của mọi file label (kể cả file rỗng) + zip automatic cũ."""
    labels_dir = Path(labels_dir)
    hashes: dict[str, str] = {}
    if not labels_dir.exists():
        return hashes
    for sub in ("manual", "automatic"):
        directory = labels_dir / sub
        if not directory.exists():
            continue
        for path in sorted(directory.glob("*.json")):
            hashes[f"labels/{sub}/{path.name}"] = _sha256(path)
    for zip_name in ("automatic.zip",):
        path = labels_dir / zip_name
        if path.is_file():
            hashes[f"labels/{zip_name}"] = _sha256(path)
        path = labels_dir / "automatic" / zip_name
        if path.is_file():
            hashes[f"labels/automatic/{zip_name}"] = _sha256(path)
    return hashes


def _manual_hashes(hashes: dict[str, str]) -> dict[str, str]:
    return {
        key: value
        for key, value in hashes.items()
        if key.startswith("labels/manual/")
    }


def _ensure_manual_unchanged(
    labels_sha256_before: dict[str, str],
    labels_dir: Path,
    context: str,
) -> None:
    """Manual labels phải bất biến trong suốt run (kể cả khi có lock)."""
    expected = _manual_hashes(labels_sha256_before)
    actual = _manual_hashes(_label_hashes(labels_dir))
    if actual != expected:
        raise RuntimeError(
            f"Manual labels bị thay đổi trong lúc chạy ({context}); "
            "hủy snapshot để tránh trộn phiên bản."
        )


def _archive_sources(
    write_dir: Path,
    labels_dir: Path,
    tables_dir: Path,
    labels_staging: Path | None,
) -> dict[str, str]:
    """Lưu bytes nguồn labels/tables vào snapshot để tái lập."""
    source = Path(write_dir) / "source"
    manual_src = Path(labels_dir) / "manual"
    auto_src = (Path(labels_staging) if labels_staging is not None else Path(labels_dir)) / "automatic"
    for sub, src in (("manual", manual_src), ("automatic", auto_src)):
        if src.exists():
            dst = source / "labels" / sub
            dst.mkdir(parents=True, exist_ok=True)
            for path in sorted(src.iterdir()):
                if path.is_file() and path.suffix in {".json", ".zip"}:
                    shutil.copy2(path, dst / path.name)
    legacy_zip = Path(labels_dir) / "automatic.zip"
    if legacy_zip.is_file():
        (source / "labels").mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy_zip, source / "labels" / "automatic.zip")
    tables_dst = source / "tables"
    tables_dst.mkdir(parents=True, exist_ok=True)
    for name in ("bibtex.json", "references.json", "references_raw_response.json"):
        path = Path(tables_dir) / name
        if path.is_file():
            shutil.copy2(path, tables_dst / name)
    hashes = _output_hashes(source)
    write_json(source / "manifest.json", {"files": hashes})
    return hashes


def _immutable_input_hashes(
    tables_dir: Path,
    elements_zip: Path | None,
    elements_path: Path | None,
) -> dict[str, str]:
    """Hash các nguồn không bị pipeline sửa: BibTeX, references, raw DOI, elements."""
    tables_dir = Path(tables_dir)
    hashes: dict[str, str] = {}
    for name in ("bibtex.json", "references.json", "references_raw_response.json"):
        path = tables_dir / name
        if path.is_file():
            hashes[name] = _sha256(path)
    if elements_zip is not None and Path(elements_zip).is_file():
        hashes["elements_zip"] = _sha256(elements_zip)
    if elements_path is not None and Path(elements_path).is_file():
        hashes["elements"] = _sha256(elements_path)
    return hashes


def _elements_member(zip_path: Path) -> str | None:
    """Tên member elements.jsonl trong ZIP, hoặc None nếu thiếu."""
    if not Path(zip_path).is_file():
        return None
    try:
        with zipfile.ZipFile(zip_path) as zf:
            members = [n for n in zf.namelist() if Path(n).name == "elements.jsonl"]
            return members[0] if members else None
    except zipfile.BadZipFile:
        return None


def _code_commit() -> str | None:
    """Git commit đang chạy (ưu tiên env, fallback git rev-parse)."""
    for key in ("M3_CODE_COMMIT", "GIT_COMMIT"):
        value = os.environ.get(key)
        if value:
            return value.strip()
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[2],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _code_provenance() -> dict[str, Any]:
    """Commit + dirty hash + phiên bản Python/dependency."""
    import hashlib

    status: str | None = None
    try:
        status = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=Path(__file__).resolve().parents[2],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        status = None
    dependencies: dict[str, str | None] = {}
    for module_name in ("pyarrow", "pandas", "numpy"):
        try:
            dependencies[module_name] = __import__(module_name).__version__
        except (ImportError, AttributeError):
            dependencies[module_name] = None
    root = Path(__file__).resolve().parents[2]
    source_files = [
        "src/m3_matching/prepare_dataset.py",
        "src/m3_matching/labelling.py",
        "src/m3_matching/dataset.py",
        "src/m3_matching/features.py",
        "src/m3_matching/split.py",
        "src/m3_matching/cleaning.py",
        "src/m3_matching/references_io.py",
        "src/m3_matching/audit_snapshot.py",
        "src/m3_matching/weak_negative.py",
        "src/common/ids.py",
    ]
    source_sha256 = {
        rel: _sha256(root / rel)
        for rel in source_files
        if (root / rel).is_file()
    }
    return {
        "commit": _code_commit(),
        "source_sha256": source_sha256,
        "dirty": bool(status and status.strip()) if status is not None else None,
        "dirty_sha256": (
            hashlib.sha256(status.encode("utf-8")).hexdigest()
            if status is not None
            else None
        ),
        "python": sys.version.split()[0],
        "dependencies": dependencies,
    }


def _partition_sha(partition_map: dict[str, str]) -> str:
    import hashlib

    payload = json.dumps(partition_map, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _read_expected_ids(path: Path) -> set[str]:
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [line.strip() for line in text.splitlines() if line.strip()]
    if not isinstance(data, list):
        raise ValueError(f"Expected IDs file phải là JSON list hoặc text: {path}")
    return {str(item) for item in data}


def _resolve_final_dir(
    tables_dir: Path, prepared_dataset_dir: Path | None
) -> Path:
    if prepared_dataset_dir:
        return Path(prepared_dataset_dir)
    return Path(tables_dir).parent / "prepared_dataset"


def _same_device(path_a: Path, path_b: Path) -> bool:
    try:
        return os.stat(path_a).st_dev == os.stat(path_b).st_dev
    except OSError:
        return False


@contextmanager
def _snapshot_lock(final_dir: Path):
    """Khóa 1 run cho mỗi final_dir; tránh 2 process cùng ghi một snapshot."""
    lock_path = Path(final_dir).with_name(f"{Path(final_dir).name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise RuntimeError(
            f"Snapshot đang được process khác ghi (lock: {lock_path}). "
            "Nếu chắc chắn không có run nào, xóa file lock rồi chạy lại."
        ) from exc
    try:
        os.write(fd, f"{os.getpid()} {time.time()}\n".encode("ascii"))
        os.close(fd)
        yield
    finally:
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


def _verify_prepared_outputs(
    write_dir: Path,
    dataset_stats: dict[str, Any],
    n_unknown: int,
    n_auto_abstentions: int,
) -> dict[str, str]:
    """Kiểm tra sâu các Parquet trong staging trước khi publish.

    Ngoài footer/số dòng, kiểm tra:
    - kiểu cột (ID là string, label là integer, feature là floating);
    - label chỉ nhận 0/1;
    - feature hữu hạn, không null;
    - positive pair có groundtruth == ref_arxiv_id;
    - key (arxiv_id, citation_key, ref_arxiv_id) không trùng trong từng split;
    - tổng label của dataset_pairs bằng tổng label các split.

    Raise RuntimeError nếu sai. Trả về {tên file: sha256}.
    """
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    write_dir = Path(write_dir)
    required = [
        "dataset_pairs.parquet",
        "train_pairs.parquet",
        "valid_pairs.parquet",
        "test_pairs.parquet",
        "unknown.parquet",
        "auto_abstentions.parquet",
        "dataset_report.json",
        "schema.json",
        "partition_map.json",
    ]
    for name in required:
        if not (write_dir / name).is_file():
            raise RuntimeError(f"Staging thiếu file bắt buộc: {write_dir / name}")

    expected_cols = [
        "arxiv_id", "partition", "citation_key",
        "ref_arxiv_id", "groundtruth_arxiv_id", "label",
    ] + feature_names()
    pairs_file = pq.ParquetFile(write_dir / "dataset_pairs.parquet")
    schema = pairs_file.schema_arrow
    if list(schema.names) != expected_cols:
        raise RuntimeError(
            "Schema dataset_pairs.parquet sai: "
            f"{schema.names} != {expected_cols}"
        )

    id_columns = [
        "arxiv_id", "partition", "citation_key",
        "ref_arxiv_id", "groundtruth_arxiv_id",
    ]

    def check_types(candidate_schema, label: str) -> None:
        if list(candidate_schema.names) != expected_cols:
            raise RuntimeError(f"Schema {label} sai: {candidate_schema.names}")
        for name in id_columns:
            dtype = candidate_schema.field(name).type
            if not (pa.types.is_string(dtype) or pa.types.is_large_string(dtype)):
                raise RuntimeError(
                    f"{label}: cột {name} phải là string, nhận {dtype}."
                )
        if not pa.types.is_integer(candidate_schema.field("label").type):
            raise RuntimeError(
                f"{label}: cột label phải là integer, nhận "
                f"{candidate_schema.field('label').type}."
            )
        for name in feature_names():
            dtype = candidate_schema.field(name).type
            if not pa.types.is_floating(dtype):
                raise RuntimeError(
                    f"{label}: feature {name} phải là floating, nhận {dtype}."
                )

    check_types(schema, "dataset_pairs.parquet")

    expected_total = sum(c["total"] for c in dataset_stats["counts"].values())
    if pairs_file.metadata.num_rows != expected_total:
        raise RuntimeError(
            f"dataset_pairs.parquet có {pairs_file.metadata.num_rows} dòng, "
            f"kỳ vọng {expected_total}."
        )

    def _key_duplicates(path: Path) -> int:
        """Số key trùng (0 nếu không trùng); dùng count_distinct nếu có."""
        table = pq.read_table(
            path, columns=["arxiv_id", "citation_key", "ref_arxiv_id"]
        )
        try:
            combined = pc.binary_join_element_wise(
                table["arxiv_id"], table["citation_key"],
                table["ref_arxiv_id"], "\x1f",
            )
            distinct = pc.count_distinct(combined).as_py()
        except (AttributeError, pa.ArrowNotImplementedError):
            seen: set[tuple[str, str, str]] = set()
            for key in zip(
                table["arxiv_id"].to_pylist(),
                table["citation_key"].to_pylist(),
                table["ref_arxiv_id"].to_pylist(),
            ):
                if key in seen:
                    return -1
                seen.add(key)
            distinct = len(seen)
        return table.num_rows - distinct

    label_sums: dict[str, int] = {}
    for part in ("train", "valid", "test"):
        path = write_dir / f"{part}_pairs.parquet"
        part_file = pq.ParquetFile(path)
        part_schema = part_file.schema_arrow
        check_types(part_schema, f"{part}_pairs.parquet")
        expected = dataset_stats["counts"][part]["total"]
        if part_file.metadata.num_rows != expected:
            raise RuntimeError(
                f"{part}_pairs.parquet có {part_file.metadata.num_rows} dòng, "
                f"kỳ vọng {expected}."
            )

        part_label_sum = 0
        label_type = part_schema.field("label").type
        for batch in part_file.iter_batches(
            batch_size=200_000,
            columns=["label", "partition", "groundtruth_arxiv_id", "ref_arxiv_id"]
            + feature_names(),
        ):
            labels = batch.column("label")
            values = set(pc.unique(labels).to_pylist())
            if not values <= {0, 1}:
                raise RuntimeError(
                    f"{part}_pairs.parquet có label ngoài 0/1: {sorted(values)}."
                )
            part_label_sum += int(
                labels.to_numpy(zero_copy_only=False).sum()
            )

            wrong_partition = pc.sum(
                pc.invert(
                    pc.fill_null(
                        pc.equal(batch.column("partition"), pa.scalar(part)),
                        False,
                    )
                )
            ).as_py() or 0
            if wrong_partition:
                raise RuntimeError(
                    f"{part}_pairs.parquet có {wrong_partition} dòng sai partition."
                )

            positive = pc.equal(labels, pa.scalar(1, type=label_type))
            negative = pc.equal(labels, pa.scalar(0, type=label_type))
            gt_eq_ref = pc.equal(
                batch.column("groundtruth_arxiv_id"),
                batch.column("ref_arxiv_id"),
            )
            bad_positive = pc.sum(
                pc.and_(
                    pc.fill_null(positive, False),
                    pc.invert(pc.fill_null(gt_eq_ref, False)),
                )
            ).as_py() or 0
            if bad_positive:
                raise RuntimeError(
                    f"{part}_pairs.parquet có {bad_positive} positive pair "
                    "mà groundtruth != ref_arxiv_id."
                )
            bad_negative = pc.sum(
                pc.and_(
                    pc.fill_null(negative, False),
                    pc.fill_null(gt_eq_ref, False),
                )
            ).as_py() or 0
            if bad_negative:
                raise RuntimeError(
                    f"{part}_pairs.parquet có {bad_negative} negative pair "
                    "mà groundtruth == ref_arxiv_id."
                )

            for name in feature_names():
                column = batch.column(name)
                if column.null_count:
                    raise RuntimeError(
                        f"{part}_pairs.parquet feature {name} có null."
                    )
                if not pc.all(pc.is_finite(column)).as_py():
                    raise RuntimeError(
                        f"{part}_pairs.parquet feature {name} có NaN/Inf."
                    )

        duplicates = _key_duplicates(path)
        if duplicates:
            raise RuntimeError(
                f"{part}_pairs.parquet có {duplicates} key trùng "
                "(arxiv_id, citation_key, ref_arxiv_id)."
            )
        label_sums[part] = part_label_sum

    dataset_label_sum = 0
    for batch in pq.ParquetFile(
        write_dir / "dataset_pairs.parquet"
    ).iter_batches(batch_size=200_000, columns=["label"]):
        dataset_label_sum += int(
            batch.column("label").to_numpy(zero_copy_only=False).sum()
        )
    if dataset_label_sum != sum(label_sums.values()):
        raise RuntimeError(
            "Tổng positive của dataset_pairs.parquet không bằng tổng các split: "
            f"{dataset_label_sum} != {sum(label_sums.values())}."
        )

    for name, expected in (
        ("unknown.parquet", n_unknown),
        ("auto_abstentions.parquet", n_auto_abstentions),
    ):
        got = pq.ParquetFile(write_dir / name).metadata.num_rows
        if got != expected:
            raise RuntimeError(f"{name} có {got} dòng, kỳ vọng {expected}.")

    return {
        item.relative_to(write_dir).as_posix(): _sha256(item)
        for item in sorted(write_dir.rglob("*"))
        if item.is_file()
    }


def _run_preparation_pipeline_impl(
    tables_dir: Path,
    labels_dir: Path,
    k: int = 1,
    seed: int = 42,
    demo: bool = False,
    max_auto: int = 0,
    elements_path: Path | None = None,
    elements_zip: Path | None = None,
    prepared_dataset_dir: Path | None = None,
    overwrite: bool = False,
    n_publications_total: int | None = None,
    expected_publication_ids: set[str] | None = None,
    allow_degraded_elements: bool = False,
    require_elements: bool = False,
    staging_dir: Path | None = None,
    archive_sources: bool = True,
    m2_manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Quy trình chuẩn bị dữ liệu đầy đủ."""
    run_id = _run_id()
    # Recovery phải chạy TRƯỚC guard "output đã tồn tại": nếu run trước crash
    # sau khi publish nhưng trước khi commit labels, snapshot đã có manifest nên
    # guard sẽ chặn và journal không bao giờ được xử lý.
    _recover_labels_journal(labels_dir)
    # Chặn ghi đè TRƯỚC mọi thao tác có thể sửa labels/tables. Trước đây guard
    # nằm sau bước refresh/save auto labels nên một lần chạy bị từ chối vẫn có
    # thể làm đổi labels/automatic/*.json, phá tính nhất quán snapshot.
    my_m3_dir = tables_dir.parent
    final_dir = _resolve_final_dir(tables_dir, prepared_dataset_dir)
    if final_dir.exists() and any(final_dir.iterdir()) and not overwrite:
        raise FileExistsError(
            f"Output folder is not empty; refusing to overwrite: {final_dir}. "
            "Dùng overwrite=True/--overwrite nếu thực sự muốn tạo snapshot mới."
        )
    if staging_dir is not None:
        staging_path = Path(staging_dir)
        if staging_path.exists() and any(staging_path.iterdir()):
            raise FileExistsError(
                f"Staging dir is not empty; refusing to reuse: {staging_path}"
            )

    if demo:
        create_demo_data_if_missing(tables_dir, labels_dir, k=k)

    bib_path = tables_dir / "bibtex.json"
    ref_path = tables_dir / "references.json"

    if not bib_path.exists() or not ref_path.exists():
        raise FileNotFoundError(
            f"Không tìm thấy {bib_path} hoặc {ref_path}. "
            "Hãy chạy Milestone 1 và 2 trước, hoặc truyền cờ --demo để chạy thử nghiệm!"
        )

    from src.m3_matching.labelling import load_manual_paper_ids

    resolved_elements_path = elements_path or (tables_dir / "elements.jsonl")
    immutable_input_sha256 = _immutable_input_hashes(
        tables_dir, elements_zip, resolved_elements_path
    )
    m2_manifest = None
    if m2_manifest_path is not None:
        m2_manifest = read_json(Path(m2_manifest_path))
        declared = m2_manifest.get("input_sha256", m2_manifest)
        for key in ("bibtex.json", "references.json", "references_raw_response.json", "elements_zip"):
            expected = declared.get(key)
            actual = immutable_input_sha256.get(key)
            if expected is not None and expected != actual:
                raise ValueError(
                    f"M2 manifest lệch {key}: {actual} != {expected}"
                )
    labels_sha256_before = _label_hashes(labels_dir)
    selected_manual_ids = load_manual_paper_ids(labels_dir)
    code_provenance = _code_provenance()

    all_bib = read_json(bib_path)
    all_refs = read_json(ref_path)
    from src.m3_matching.references_io import enrich_from_tables_dir

    all_refs = enrich_from_tables_dir(all_refs, tables_dir)

    LOG.info("Đã đọc %d dòng BibTeX và %d dòng References.", len(all_bib), len(all_refs))

    elements_label = ""
    elements_status = "not_provided"
    elements_degraded = False
    if elements_zip is not None:
        member = _elements_member(elements_zip)
        elements_label = f"{elements_zip}!{member or 'elements.jsonl'}"
        if member is None:
            message = (
                f"Không tìm thấy elements.jsonl trong {elements_zip} (hoặc ZIP hỏng)."
            )
            if not allow_degraded_elements:
                raise FileNotFoundError(
                    message + " Truyền allow_degraded_elements=True nếu chấp nhận "
                    "cite_count=0 (degraded mode)."
                )
            elements_degraded = True
            elements_status = "missing_member"
            element_records = iter(())
            LOG.warning("%s cite_count sẽ = 0 (degraded mode).", message)
        else:
            elements_status = "ok"
            element_records = _iter_elements_from_zip(elements_zip)
            LOG.info(
                "Streaming elements từ %s: cite_count sẽ được đếm từ lệnh \\cite trong M2.",
                elements_label,
            )
    else:
        elements_label = str(resolved_elements_path)
        if resolved_elements_path.exists():
            element_records = read_jsonl(resolved_elements_path)
            elements_status = "ok" if element_records else "empty"
            if not element_records:
                elements_degraded = True
                if require_elements:
                    raise ValueError(
                        f"elements rỗng nhưng require_elements=True: {resolved_elements_path}"
                    )
            LOG.info(
                "Đã đọc %d dòng elements từ %s: cite_count sẽ được đếm từ lệnh \\cite trong M2.",
                len(element_records),
                elements_label,
            )
        else:
            if (elements_path is not None or require_elements) and not allow_degraded_elements:
                raise FileNotFoundError(
                    f"Không tìm thấy elements path: {resolved_elements_path}."
                )
            element_records = []
            elements_status = "missing_file"
            elements_degraded = True
            LOG.warning(
                "Không có elements.jsonl (%s): cite_count sẽ = 0 cho mọi cặp (sentinel). "
                "Truyền --elements-zip (ZIP M2) hoặc --elements-path nếu muốn dùng đặc trưng này.",
                elements_label,
            )

    # 1. Tập bài báo có đủ cả BibTeX (M2) lẫn references (M1)
    bibs_by_paper: dict[str, list[dict[str, Any]]] = {}
    for b in all_bib:
        bibs_by_paper.setdefault(b["arxiv_id"], []).append(b)
    refs_by_paper: dict[str, list[dict[str, Any]]] = {}
    for r in all_refs:
        refs_by_paper.setdefault(r["arxiv_id"], []).append(r)

    # Chỉ paper có ít nhất 1 reference mang arXiv ID mới có ứng viên để ghép.
    bib_papers = {pid for pid, rows in bibs_by_paper.items() if rows}
    ref_papers = {
        pid for pid, rows in refs_by_paper.items()
        if any(r.get("ref_arxiv_id") for r in rows)
    }
    available_papers = sorted(bib_papers & ref_papers)
    available_set = set(available_papers)

    # Preflight mẫu số quota TRƯỚC mọi mutation labels.
    if n_publications_total is None:
        if not demo:
            raise ValueError(
                "Production yêu cầu n_publications_total (tổng publication được "
                "giao từ manifest M1) để tính đúng mẫu số quota auto 10%. "
                "Chỉ chế độ --demo mới được fallback về len(bibs_by_paper)."
            )
        n_publications_total = len(bibs_by_paper)
        LOG.warning(
            "Chế độ demo không có n_publications_total; dùng số paper có BibTeX "
            "(%d) làm mẫu số quota.",
            n_publications_total,
        )

    # Đối chiếu membership với danh sách M1 đã chốt (nếu caller truyền vào).
    membership: dict[str, Any] = {
        "provided": expected_publication_ids is not None,
    }
    if expected_publication_ids is not None:
        expected_ids = {
            normalized
            for value in expected_publication_ids
            if (normalized := _normalize_optional_id(value)) is not None
        }
        input_ids = {
            normalized
            for value in (set(bibs_by_paper) | set(refs_by_paper))
            if (normalized := _normalize_optional_id(value)) is not None
        }
        manual_ids_normalized = {
            normalized
            for value in selected_manual_ids
            if (normalized := _normalize_optional_id(value)) is not None
        }
        unexpected = sorted(input_ids - expected_ids)
        manual_unexpected = sorted(manual_ids_normalized - expected_ids)
        membership.update({
            "expected_count": len(expected_ids),
            "unexpected_input_ids": unexpected[:50],
            "n_unexpected_input_ids": len(unexpected),
            "manual_not_in_expected": manual_unexpected,
        })
        if len(expected_ids) != n_publications_total:
            raise ValueError(
                "n_publications_total không khớp số ID M1: "
                f"{n_publications_total} != {len(expected_ids)}."
            )
        if unexpected:
            raise ValueError(
                "Có arxiv_id đầu vào nằm ngoài danh sách M1 (fail-closed), "
                f"ví dụ: {unexpected[:20]}"
            )
        if manual_unexpected:
            raise ValueError(
                "Manual paper nằm ngoài danh sách publication M1: "
                + ", ".join(manual_unexpected)
            )

    def n_arxiv_refs(pid: str) -> int:
        return sum(1 for r in refs_by_paper.get(pid, []) if r.get("ref_arxiv_id"))

    # 2. Đọc nhãn đã có, bỏ các bài không đủ dữ liệu để ghép cặp
    labels = load_labels(labels_dir)
    orphan_labels = sorted(set(labels) - available_set)
    orphan_query_count = sum(len(labels[pid]) for pid in orphan_labels)
    if orphan_labels:
        LOG.warning(
            "Bỏ qua %d bài có nhãn nhưng thiếu BibTeX hoặc references arXiv: %s",
            len(orphan_labels),
            orphan_labels[:10],
        )
        labels = {pid: rows for pid, rows in labels.items() if pid in available_set}

    manual_empty_ids = selected_manual_ids - set(labels)
    manual_orphan_ids = sorted(set(orphan_labels) & selected_manual_ids)
    if manual_empty_ids:
        LOG.warning(
            "Có %d manual paper chưa có nhãn (file rỗng hoặc bị loại vì thiếu nguồn): %s. "
            "Các paper này được giữ trong manual pool, KHÔNG chuyển sang automatic.",
            len(manual_empty_ids), sorted(manual_empty_ids),
        )
    if manual_orphan_ids:
        LOG.warning(
            "Manual paper có nhãn nhưng thiếu BibTeX/reference (bị loại khỏi pairs): %s",
            manual_orphan_ids,
        )

    # Manual file rỗng không được trùng ID với auto cũ trước khi refresh.
    existing_auto_ids = {
        pid for pid, entries in labels.items()
        if any(e.get("source") == "auto" for e in entries)
    }
    overlap_selected = selected_manual_ids & existing_auto_ids
    if overlap_selected:
        raise ValueError(
            "Manual file rỗng/selected trùng publication với auto cũ: "
            + ", ".join(sorted(overlap_selected))
        )

    # Refresh auto records trong bộ nhớ; chỉ ghi file SAU khi quota pass.
    auto_labels_to_save: dict[str, list[dict[str, Any]]] = {}
    for pid, entries in list(labels.items()):
        if entries and entries[0].get("source") == "auto":
            auto_rows = auto_label_publication(pid, bibs_by_paper[pid], refs_by_paper[pid])
            labels[pid] = auto_rows
            auto_labels_to_save[pid] = auto_rows

    manual_papers = [
        pid for pid, entries in labels.items()
        if any(e.get("source") == "manual" for e in entries)
    ]
    LOG.info("Tìm thấy %d bài báo gán nhãn thủ công (Manual): %s", len(manual_papers), manual_papers)

    # 3. Tự động gán nhãn cho các bài chưa có nhãn (mọi entry của paper được chọn).
    #    Q&A #8.2: ưu tiên paper match tự động được NHIỀU NHẤT. Khi có cap mới cần
    #    xếp hạng 2 pass; khi max_auto=0 (mặc định) gán trực tiếp 1 pass.
    auto_candidates = [
        pid for pid in available_papers
        if pid not in labels and pid not in selected_manual_ids
        and bibs_by_paper.get(pid) and n_arxiv_refs(pid) > 0
    ]
    existing_auto = sum(
        1 for entries in labels.values()
        if any(e.get("source") == "auto" for e in entries)
    )
    n_auto_added = 0
    if max_auto == 0:
        for pid in auto_candidates:
            auto_rows = auto_label_publication(
                pid, bibs_by_paper.get(pid, []), refs_by_paper.get(pid, [])
            )
            if auto_rows:
                labels[pid] = auto_rows
                auto_labels_to_save[pid] = auto_rows
                n_auto_added += 1
    else:
        auto_ranked: list[tuple[int, int, str]] = []
        for pid in auto_candidates:
            rows = auto_label_publication(
                pid, bibs_by_paper[pid], refs_by_paper[pid]
            )
            n_matched = sum(
                1 for row in rows
                if str(row.get("groundtruth_arxiv_id") or "").strip()
            )
            auto_ranked.append(
                (n_matched, len(bibs_by_paper[pid]) * n_arxiv_refs(pid), pid)
            )
        auto_ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)

        for _n_matched, _pairs, pid in auto_ranked:
            if existing_auto + n_auto_added >= max_auto:
                break
            auto_rows = auto_label_publication(
                pid, bibs_by_paper.get(pid, []), refs_by_paper.get(pid, [])
            )
            if auto_rows:
                labels[pid] = auto_rows
                auto_labels_to_save[pid] = auto_rows
                n_auto_added += 1
    if n_auto_added:
        LOG.info("Sẽ lưu %d auto label files sau khi quota pass", n_auto_added)

    # 4. Kiểm tra quota
    bibtex_counts = {
        pid: len(bibs_by_paper[pid])
        for pid in available_papers
    }
    bibtex_keys = {
        pid: {str(row.get("citation_key") or "").strip() for row in bibs_by_paper[pid]}
        for pid in available_papers
    }
    candidate_refs = {
        pid: {
            normalized
            for row in rows
            if (normalized := _normalize_optional_id(row.get("ref_arxiv_id"))) is not None
        }
        for pid, rows in refs_by_paper.items()
    }
    validate_label_quota(
        labels,
        n_publications_total=n_publications_total,
        k=k,
        bibtex_counts=bibtex_counts,
        bibtex_keys=bibtex_keys,
        candidate_refs=candidate_refs,
        extra_manual_ids=manual_empty_ids,
    )
    LOG.info("Đã kiểm tra Hạn mức (Quota) của thầy: ĐẠT CHUẨN 100%%!")

    # 5. Phân chia tập dữ liệu train / valid / test
    partition_map = split_publications(labels, seed=seed, k=k)
    partition_map_sha256 = _partition_sha(partition_map)
    test_pids = [pid for pid, p in partition_map.items() if p == "test"]
    valid_pids = [pid for pid, p in partition_map.items() if p == "valid"]
    train_pids = [pid for pid, p in partition_map.items() if p == "train"]

    LOG.info("Phân chia tập (k=%d, seed=%d):", k, seed)
    LOG.info("  - Test set  (%d bài): %s", len(test_pids), test_pids)
    LOG.info("  - Valid set (%d bài): %s", len(valid_pids), valid_pids)
    LOG.info("  - Train set (%d bài): %s", len(train_pids), train_pids)

    # Ghi auto labels vào staging; chỉ commit vào labels_dir sau khi snapshot publish.
    labels_staging = None
    if auto_labels_to_save:
        labels_staging = labels_dir.with_name(
            f"{labels_dir.name}.staging-{run_id}"
        )
        if labels_staging.exists():
            shutil.rmtree(labels_staging)
        labels_staging.mkdir(parents=True, exist_ok=True)
        for pid, rows in auto_labels_to_save.items():
            save_labels(pid, rows, labels_staging)
        LOG.info(
            "Đã chuẩn bị %d auto label files trong staging",
            len(auto_labels_to_save),
        )


    # 6. Sinh tập dữ liệu cặp (Pairs Dataset) với 14 đặc trưng và nhãn 0/1
    LOG.info("Đang sinh tập dữ liệu cặp ứng viên và trích xuất 14 đặc trưng...")
    
    # final_dir đã được xác định và guard ở đầu hàm; chỉ tạo staging tại đây.
    if staging_dir is not None:
        write_dir = Path(staging_dir)
        if write_dir.exists() and any(write_dir.iterdir()):
            raise FileExistsError(
                f"Staging dir is not empty; refusing to reuse: {write_dir}"
            )
        write_dir.mkdir(parents=True, exist_ok=True)
    else:
        write_dir = final_dir.with_name(f"{final_dir.name}.staging-{run_id}")
        if write_dir.exists():
            shutil.rmtree(write_dir)
        write_dir.mkdir(parents=True, exist_ok=True)
    
    try:
        dataset_stats = generate_training_dataset(
            labels=labels,
            partition_map=partition_map,
            bibtex_records=all_bib,
            reference_records=all_refs,
            output_dir=write_dir,
            element_records=element_records,
        )
    except Exception:
        shutil.rmtree(write_dir, ignore_errors=True)
        if labels_staging is not None:
            shutil.rmtree(labels_staging, ignore_errors=True)
        raise

    # Nguồn bất biến không được đổi giữa lúc đọc và lúc publish.
    if _immutable_input_hashes(
        tables_dir, elements_zip, resolved_elements_path
    ) != immutable_input_sha256:
        shutil.rmtree(write_dir, ignore_errors=True)
        if labels_staging is not None:
            shutil.rmtree(labels_staging, ignore_errors=True)
        raise RuntimeError(
            "Nguồn BibTeX/references/raw DOI/elements bị thay đổi trong lúc chạy. "
            "Hủy snapshot để tránh trộn phiên bản."
        )

    try:
        _ensure_manual_unchanged(
            labels_sha256_before, labels_dir, "sau khi generate dataset"
        )
    except Exception:
        shutil.rmtree(write_dir, ignore_errors=True)
        if labels_staging is not None:
            shutil.rmtree(labels_staging, ignore_errors=True)
        raise

    try:
        # 6b. Xuất RIÊNG các entry "unknown" (chưa xác định reference) cho phương
        #     pháp khác dùng sau. KHÔNG trộn vào train/valid/test_pairs.parquet.
        unknown_columns = [
            "arxiv_id", "partition", "citation_key",
            "groundtruth_arxiv_id", "source", "review_status",
        ]
        unknown_rows: list[dict[str, Any]] = []
        for pid, rows in labels.items():
            for row in rows:
                status = str(
                    row.get("label_status") or row.get("review_status") or ""
                ).strip().lower()
                has_gt = bool(str(row.get("groundtruth_arxiv_id") or "").strip())
                if status == "unknown" or (not status and not has_gt):
                    unknown_rows.append({
                        "arxiv_id": pid,
                        "partition": partition_map.get(pid, "unassigned"),
                        "citation_key": row.get("citation_key"),
                        "groundtruth_arxiv_id": None,
                        "source": row.get("source"),
                        "review_status": "unknown",
                    })
        import pandas as pd
        pd.DataFrame(unknown_rows, columns=unknown_columns).to_parquet(
            write_dir / "unknown.parquet", index=False
        )
        LOG.info(
            "Đã xuất riêng %d entry unknown -> %s",
            len(unknown_rows),
            write_dir / "unknown.parquet",
        )

        # 6c. Xuất RIÊNG auto abstentions (heuristic auto_no_match) để phân tích.
        #     KHÔNG coi đây là negative đã xác nhận; pairs vẫn theo candidate matrix.
        auto_abstention_columns = [
            "arxiv_id", "partition", "citation_key", "null_reason", "source",
        ]
        auto_abstention_rows: list[dict[str, Any]] = []
        for pid, rows in labels.items():
            for row in rows:
                if str(row.get("source") or "").strip().lower() != "auto":
                    continue
                if str(row.get("label_status") or "").strip().lower() != "auto_no_match":
                    continue
                auto_abstention_rows.append({
                    "arxiv_id": pid,
                    "partition": partition_map.get(pid, "unassigned"),
                    "citation_key": row.get("citation_key"),
                    "null_reason": row.get("null_reason"),
                    "source": "auto",
                })
        pd.DataFrame(
            auto_abstention_rows, columns=auto_abstention_columns
        ).to_parquet(
            write_dir / "auto_abstentions.parquet", index=False
        )
        LOG.info(
            "Đã xuất riêng %d auto abstentions -> %s",
            len(auto_abstention_rows),
            write_dir / "auto_abstentions.parquet",
        )

        # Auditable query and candidate-coverage counts for this snapshot.
        pair_query_keys = dataset_stats["pair_query_keys"]
        query_breakdown, gt_outside = build_query_stats(
            labels, partition_map, refs_by_paper, pair_query_keys
        )
        query_totals = _sum_query_buckets([
            counts
            for splits in query_breakdown.values()
            for counts in splits.values()
        ])
        query_stats_by_partition: dict[str, dict[str, int]] = {}
        for partition in ("train", "valid", "test", "unassigned"):
            buckets = [
                splits[partition]
                for splits in query_breakdown.values()
                if partition in splits
            ]
            if buckets:
                query_stats_by_partition[partition] = _sum_query_buckets(buckets)

        unresolved = query_totals["unknown"]
        confirmed_no_match = query_totals["no_match"]
        automatic_no_match = query_totals["auto_no_match"]
        known_gt = query_totals["match"] + query_totals["gt_outside_candidate_pool"]
        inside_gt = query_totals["match"]
        labeled_queries = query_totals["total"] - unresolved
        automatic_stats = query_breakdown.get("automatic", {})
        automatic_queries_total = sum(bucket["total"] for bucket in automatic_stats.values())
        automatic_queries_unknown = sum(bucket["unknown"] for bucket in automatic_stats.values())
        evaluation_scope_by_partition = {
            partition: {
                **counts,
                "queries_labeled": counts["total"] - counts["unknown"],
                "mrr_at_5_evaluated_denominator": counts["match"],
                "mrr_at_5_strict_denominator": counts["total"] - counts["unknown"],
            }
            for partition, counts in query_stats_by_partition.items()
        }
        evaluation_scope = {
            "queries_total": query_totals["total"],
            "queries_labeled": labeled_queries,
            "queries_with_known_gt": known_gt,
            "queries_with_gt_inside_candidate_pool": inside_gt,
            "queries_with_gt_outside_candidate_pool": query_totals["gt_outside_candidate_pool"],
            "queries_unknown": unresolved,
            "queries_confirmed_no_match": confirmed_no_match,
            "queries_with_pairs": query_totals["queries_with_pairs"],
            "queries_without_pairs": query_totals["queries_without_pairs"],
            "candidate_coverage": (inside_gt / known_gt) if known_gt else None,
            "mrr_at_5_evaluated_denominator": inside_gt,
            "mrr_at_5_strict_denominator": labeled_queries,
            "by_partition": evaluation_scope_by_partition,
            "note": (
                "Evaluated MRR uses only confirmed GTs inside the candidate pool. Strict "
                "MRR uses every resolved labeled query on the evaluated partition; "
                "manual no_match, automatic no-match decisions, and GT-outside queries contribute RR=0. Unknown queries are "
                "unresolved, excluded from both MRR denominators and training pairs, "
                "and are never relabeled as no_match."
            ),
        }

        source_hashes = dict(immutable_input_sha256)
        _ensure_manual_unchanged(
            labels_sha256_before, labels_dir, "trước khi ghi report"
        )
        labels_sha256_after = _combined_label_hashes(
            labels_dir, labels_staging
        )

        weak_negative_pairs = 0
        for pid, rows in labels.items():
            n_candidates = len(candidate_refs.get(pid, set()))
            for row in rows:
                status = str(row.get("label_status") or "").strip().lower()
                if status == "auto_no_match":
                    weak_negative_pairs += n_candidates
        total_negative_pairs = sum(
            counts["negative"] for counts in dataset_stats["counts"].values()
        )

        report = {
            "publications_with_labels": len(labels),
            "queries_total": query_totals["total"],
            "queries_with_candidate_pairs": len(pair_query_keys),
            "gt_null_queries": unresolved + confirmed_no_match + automatic_no_match,
            "gt_null_unresolved_queries": unresolved,
            "confirmed_no_match_queries": confirmed_no_match,
            "automatic_no_match_queries": automatic_no_match,
            "automatic_queries_total": automatic_queries_total,
            "automatic_queries_unresolved": automatic_queries_unknown,
            "automatic_labeling_complete": automatic_queries_unknown == 0,
            "gt_outside_candidate_pool": gt_outside,
            "gt_outside_candidate_pool_count": len(gt_outside),
            "query_breakdown_by_source_and_split": query_breakdown,
            "query_stats_by_source_and_split": query_breakdown,
            "query_stats_by_partition": query_stats_by_partition,
            "query_totals": query_totals,
            "evaluation_scope": evaluation_scope,
            "pairs": dataset_stats["pairs"],
            "publications_missing_bibtex_or_arxiv_references": len(orphan_labels),
            "orphan_label_queries_excluded": orphan_query_count,
            "queries_omitted_from_pairs": query_totals["queries_without_pairs"] + orphan_query_count,
        "unknown_label_entries": len(unknown_rows),
        "auto_abstention_entries": len(auto_abstention_rows),
        "weak_negative_queries": automatic_no_match,
        "verified_negative_queries": confirmed_no_match,
        "weak_negative_pairs": weak_negative_pairs,
        "negative_pairs_total": total_negative_pairs,
        "weak_negative_note": (
            "auto_no_match pairs là weak negatives do heuristic, không phải "
            "negative đã được con người xác nhận. Dùng module weak_negative "
            "để tạo biến thể drop/downweight cho Train/Valid."
        ),
        "n_publications_total": n_publications_total,
            "code_commit": code_provenance["commit"],
            "provenance": code_provenance,
            "seed": seed,
            "k": k,
            "run_id": run_id,
            "partition_map_sha256": partition_map_sha256,
            "labels_sha256_before": labels_sha256_before,
            "labels_sha256_after": labels_sha256_after,
            "manual_selected_papers": len(selected_manual_ids),
            "manual_empty_papers": sorted(manual_empty_ids),
            "manual_orphan_papers": manual_orphan_ids,
            "membership": membership,
            "elements_source": elements_label,
            "elements_status": elements_status,
            "elements_degraded": elements_degraded,
            "elements_required": require_elements,
            "m2_manifest": m2_manifest,
            "input_sha256": source_hashes,
        }
        report_path = write_dir / "dataset_report.json"
        write_json(report_path, report)
    except Exception:
        shutil.rmtree(write_dir, ignore_errors=True)
        if labels_staging is not None:
            shutil.rmtree(labels_staging, ignore_errors=True)
        raise

    # Schema sidecar + verify sâu + audit nội dung + manifest trước khi publish.
    try:
        write_json(write_dir / "partition_map.json", partition_map)
        archived_hashes: dict[str, str] = {}
        if archive_sources:
            archived_hashes = _archive_sources(
                write_dir, labels_dir, tables_dir, labels_staging
            )
            if _manual_hashes(archived_hashes) != _manual_hashes(labels_sha256_before):
                raise RuntimeError(
                    "Manual labels trong snapshot khác labels_sha256_before; "
                    "nguồn đã bị thay đổi trong lúc chạy."
                )
            archived_auto = {
                key: value for key, value in archived_hashes.items()
                if key.startswith("labels/automatic/")
            }
            expected_auto = {
                key: value for key, value in labels_sha256_after.items()
                if key.startswith("labels/automatic/")
            }
            if archived_auto != expected_auto:
                raise RuntimeError(
                    "Auto labels trong snapshot khác labels_sha256_after; "
                    "không thể đảm bảo snapshot tái lập được."
                )
            if archived_hashes.get("labels/automatic.zip") != (
                labels_sha256_after.get("labels/automatic.zip")
            ):
                raise RuntimeError(
                    "Legacy automatic.zip trong snapshot khác hash đã khóa."
                )
        import pyarrow.parquet as pq

        pairs_schema = pq.ParquetFile(
            write_dir / "dataset_pairs.parquet"
        ).schema_arrow
        schema_info = {
            "file": "dataset_pairs.parquet",
            "columns": [
                {
                    "name": field.name,
                    "type": str(field.type),
                    "nullable": field.nullable,
                }
                for field in pairs_schema
            ],
            "row_counts": {
                "dataset_pairs": sum(
                    counts["total"] for counts in dataset_stats["counts"].values()
                ),
                **{
                    part: counts["total"]
                    for part, counts in dataset_stats["counts"].items()
                },
                "unknown": len(unknown_rows),
                "auto_abstentions": len(auto_abstention_rows),
            },
            "feature_names": feature_names(),
        }
        write_json(write_dir / "schema.json", schema_info)
        _verify_prepared_outputs(
            write_dir, dataset_stats, len(unknown_rows), len(auto_abstention_rows)
        )

        # Audit nội dung trước publish: snapshot chỉ được publish khi PASS.
        # Dùng labels đã archive (manual + auto của đúng run) thay vì labels live.
        from src.m3_matching.audit_snapshot import audit_prepared_snapshot

        archived_labels_dir = (
            write_dir / "source" / "labels" if archive_sources else None
        )
        pre_audit = audit_prepared_snapshot(
            write_dir, tables_dir, labels_dir=archived_labels_dir,
            verify_manifest=False,
        )
        pre_audit["staging_dir"] = str(write_dir)
        pre_audit["prepared_dir"] = str(final_dir)
        write_json(write_dir / "audit_report.json", pre_audit)
        if pre_audit.get("status") != "PASS":
            raise RuntimeError(
                "Audit nội dung snapshot FAIL trước publish: "
                f"{pre_audit.get('errors', [])[:5]}"
            )

        output_hashes = _output_hashes(write_dir)
        manifest = {
            "schema_version": 1,
            "snapshot": final_dir.name,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "completion": True,
            "code_commit": code_provenance["commit"],
            "provenance": code_provenance,
            "seed": seed,
            "k": k,
            "run_id": run_id,
            "n_publications_total": n_publications_total,
            "input_sha256": source_hashes,
            "labels_sha256_before": labels_sha256_before,
            "labels_sha256_after": labels_sha256_after,
            "partition_map_sha256": partition_map_sha256,
            "elements_source": elements_label,
            "elements_status": elements_status,
            "elements_degraded": elements_degraded,
            "elements_required": require_elements,
            "m2_manifest": m2_manifest,
            "membership": membership,
            "manual_empty_papers": sorted(manual_empty_ids),
            "manual_orphan_papers": manual_orphan_ids,
            "output_sha256": output_hashes,
            "report_sha256": output_hashes.get("dataset_report.json"),
            "schema_sha256": output_hashes.get("schema.json"),
            "audit_sha256": output_hashes.get("audit_report.json"),
            "audit_status": pre_audit.get("status"),
        }
        write_json(write_dir / "manifest.json", manifest)
        output_hashes["manifest.json"] = _sha256(write_dir / "manifest.json")
    except Exception:
        shutil.rmtree(write_dir, ignore_errors=True)
        if labels_staging is not None:
            shutil.rmtree(labels_staging, ignore_errors=True)
        raise

    if labels_staging is not None:
        try:
            _write_commit_journal(
                labels_dir, final_dir, labels_staging, labels_sha256_after,
                run_id=run_id,
            )
        except Exception:
            shutil.rmtree(write_dir, ignore_errors=True)
            shutil.rmtree(labels_staging, ignore_errors=True)
            raise

    # Publish nguyên thư mục. Nếu staging khác filesystem (ví dụ local -> Drive),
    # copy sang thư mục tạm cạnh final, verify hash sau copy rồi mới rename.
    publish_source = write_dir
    publish_mode = "rename"
    copied_dir = None
    backup = None
    try:
        if not _same_device(write_dir, final_dir.parent):
            publish_mode = "copy_verify_rename"
            copied_dir = final_dir.with_name(
                f"{final_dir.name}.publish-{run_id}"
            )
            if copied_dir.exists():
                shutil.rmtree(copied_dir)
            shutil.copytree(write_dir, copied_dir)
            copied_hashes = _output_hashes(copied_dir)
            if copied_hashes != output_hashes:
                raise RuntimeError(
                    "Hash sau copy khác staging; hủy publish để tránh snapshot hỏng."
                )
            publish_source = copied_dir
            LOG.info("Đã copy staging sang %s và verify hash.", copied_dir)

        if final_dir.exists():
            if any(final_dir.iterdir()):
                if not overwrite:
                    raise FileExistsError(
                        "Output folder is not empty; refusing to overwrite: "
                        f"{final_dir}."
                    )
                backup = final_dir.with_name(
                    f"{final_dir.name}.bak-{run_id}"
                )
                os.replace(final_dir, backup)
                LOG.info("Đã backup snapshot cũ -> %s", backup)
            else:
                final_dir.rmdir()
        os.replace(publish_source, final_dir)
    except Exception:
        if backup is not None and not final_dir.exists():
            os.replace(backup, final_dir)
            LOG.warning("Publish thất bại; đã khôi phục snapshot cũ từ %s", backup)
        if copied_dir is not None:
            shutil.rmtree(copied_dir, ignore_errors=True)
        shutil.rmtree(write_dir, ignore_errors=True)
        if labels_staging is not None:
            shutil.rmtree(labels_staging, ignore_errors=True)
            _commit_journal_path(labels_dir).unlink(missing_ok=True)
        raise
    if publish_mode == "copy_verify_rename":
        shutil.rmtree(write_dir, ignore_errors=True)

    # Readback sau publish: hash toàn bộ file trong final phải khớp manifest.
    final_hashes = _output_hashes(final_dir)
    if final_hashes != output_hashes:
        corrupt = final_dir.with_name(
            f"{final_dir.name}.corrupt-{run_id}"
        )
        os.replace(final_dir, corrupt)
        if backup is not None and backup.exists():
            os.replace(backup, final_dir)
            LOG.warning("Readback lỗi; đã khôi phục snapshot cũ từ %s", backup)
        if labels_staging is not None:
            shutil.rmtree(labels_staging, ignore_errors=True)
            _commit_journal_path(labels_dir).unlink(missing_ok=True)
        raise RuntimeError(
            "Hash sau publish không khớp manifest; đã cách ly snapshot lỗi "
            f"tại {corrupt}."
        )
    labels_backup = None
    labels_had_automatic = (Path(labels_dir) / "automatic").exists()
    if labels_staging is not None:
        try:
            labels_backup, labels_had_automatic = _commit_auto_labels(
                labels_staging, labels_dir
            )
            if _label_hashes(labels_dir) != labels_sha256_after:
                _restore_auto_labels(
                    labels_backup, labels_dir, labels_had_automatic
                )
                raise RuntimeError(
                    "Labels sau commit không khớp labels_sha256_after trong manifest."
                )
            LOG.info("Đã commit auto labels -> %s", labels_dir)
        except Exception:
            # Rollback snapshot vừa publish nếu commit labels thất bại.
            _restore_auto_labels(
                labels_backup, labels_dir, labels_had_automatic
            )
            corrupt = final_dir.with_name(
                f"{final_dir.name}.corrupt-{run_id}"
            )
            if final_dir.exists():
                os.replace(final_dir, corrupt)
            if backup is not None and backup.exists():
                os.replace(backup, final_dir)
            shutil.rmtree(labels_staging, ignore_errors=True)
            _commit_journal_path(labels_dir).unlink(missing_ok=True)
            raise
        if labels_backup is not None and labels_backup.exists():
            shutil.rmtree(labels_backup, ignore_errors=True)
        _commit_journal_path(labels_dir).unlink(missing_ok=True)
    prepared_dataset_dir = final_dir
    report_path = final_dir / "dataset_report.json"
    manifest_path = final_dir / "manifest.json"
    LOG.info("Đã publish snapshot nguyên thư mục -> %s", final_dir)

    summary: dict[str, Any] = {
        "k_members": k,
        "n_manual_papers": len(manual_papers),
        "n_auto_papers_added_this_run": n_auto_added,
        "total_labeled_papers": len(labels),
        "splits": {
            "train": {
                "n_papers": len(train_pids),
                "n_pairs": dataset_stats["counts"]["train"]["total"],
                "n_positives": dataset_stats["counts"]["train"]["positive"],
                "n_negatives": dataset_stats["counts"]["train"]["negative"],
            },
            "valid": {
                "n_papers": len(valid_pids),
                "n_pairs": dataset_stats["counts"]["valid"]["total"],
                "n_positives": dataset_stats["counts"]["valid"]["positive"],
                "n_negatives": dataset_stats["counts"]["valid"]["negative"],
            },
            "test": {
                "n_papers": len(test_pids),
                "n_pairs": dataset_stats["counts"]["test"]["total"],
                "n_positives": dataset_stats["counts"]["test"]["positive"],
                "n_negatives": dataset_stats["counts"]["test"]["negative"],
            },
        },
        "exported_files": [
            str(prepared_dataset_dir / "train_pairs.parquet"),
            str(prepared_dataset_dir / "valid_pairs.parquet"),
            str(prepared_dataset_dir / "test_pairs.parquet"),
            str(prepared_dataset_dir / "dataset_pairs.parquet"),
            str(prepared_dataset_dir / "unknown.parquet"),
            str(prepared_dataset_dir / "auto_abstentions.parquet"),
            str(prepared_dataset_dir / "schema.json"),
            str(prepared_dataset_dir / "partition_map.json"),
            str(report_path),
            str(manifest_path),
            str(prepared_dataset_dir / "audit_report.json"),
        ],
        "feature_names": feature_names(),
        "dataset_report": str(report_path),
        "manifest": str(manifest_path),
        "audit_report": str(prepared_dataset_dir / "audit_report.json"),
        "publish_mode": publish_mode,
        "run_id": run_id,
        "code_commit": code_provenance["commit"],
        "provenance": code_provenance,
        "output_sha256": output_hashes,
        "audit": report,
        "pre_publish_audit": pre_audit,
    }

    return summary


def run_preparation_pipeline(
    tables_dir: Path,
    labels_dir: Path,
    k: int = 1,
    seed: int = 42,
    demo: bool = False,
    max_auto: int = 0,
    elements_path: Path | None = None,
    elements_zip: Path | None = None,
    prepared_dataset_dir: Path | None = None,
    overwrite: bool = False,
    n_publications_total: int | None = None,
    expected_publication_ids: set[str] | None = None,
    allow_degraded_elements: bool = False,
    require_elements: bool = False,
    staging_dir: Path | None = None,
    archive_sources: bool = True,
    m2_manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Entry point có lock theo final_dir để tránh 2 run ghi cùng snapshot."""
    final_dir = _resolve_final_dir(tables_dir, prepared_dataset_dir)
    with _snapshot_lock(final_dir):
        with _snapshot_lock(labels_dir):
            return _run_preparation_pipeline_impl(
                tables_dir=tables_dir,
                labels_dir=labels_dir,
                k=k,
                seed=seed,
                demo=demo,
                max_auto=max_auto,
                elements_path=elements_path,
                elements_zip=elements_zip,
                prepared_dataset_dir=prepared_dataset_dir,
                overwrite=overwrite,
                n_publications_total=n_publications_total,
                expected_publication_ids=expected_publication_ids,
                allow_degraded_elements=allow_degraded_elements,
                require_elements=require_elements,
                staging_dir=staging_dir,
                archive_sources=archive_sources,
                m2_manifest_path=m2_manifest_path,
            )


def main() -> None:
    _configure_utf8_stdout()
    parser = argparse.ArgumentParser(description="Script chuẩn bị dữ liệu (Milestone 3)")
    parser.add_argument("--k", type=int, default=1, help="Số lượng thành viên nhóm (1 hoặc 2)")
    parser.add_argument("--seed", type=int, default=42, help="Seed ngẫu nhiên chia split (mặc định 42)")
    parser.add_argument("--tables-dir", type=Path, default=TABLES_DIR, help="Thư mục chứa tables (mặc định data/tables)")
    parser.add_argument("--labels-dir", type=Path, default=DATA_DIR / "labels", help="Thư mục chứa labels (mặc định data/labels)")
    parser.add_argument("--demo", action="store_true", help="Tạo dữ liệu mẫu và chạy thử nếu chưa có dữ liệu M1/M2")
    parser.add_argument("--max-auto", type=int, default=0, help="Tổng số bài auto tối đa (0 = gán tất cả)")
    parser.add_argument("--elements-path", type=Path, default=None, help="elements.jsonl (mặc định <tables-dir>/elements.jsonl)")
    parser.add_argument("--elements-zip", type=Path, default=None, help="ZIP M2 chứa elements.jsonl (đọc trực tiếp, không giải nén)")
    parser.add_argument(
        "--prepared-dataset-dir",
        type=Path,
        default=None,
        help="Thư mục output riêng cho snapshot dataset; phải rỗng hoặc chưa tồn tại",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Cho phép thay thế snapshot output đã tồn tại (backup bản cũ trước khi ghi)",
    )
    parser.add_argument(
        "--n-publications-total",
        type=int,
        default=None,
        help="Tổng số publication được giao (manifest M1) dùng làm mẫu số quota auto 10%; bắt buộc trừ --demo",
    )
    parser.add_argument(
        "--m2-manifest",
        type=Path,
        default=None,
        help="Manifest M2 (JSON) để đối chiếu bibtex/references/elements hash",
    )
    parser.add_argument(
        "--no-archive-sources",
        action="store_false",
        dest="archive_sources",
        default=True,
        help="Không copy bytes tables/labels vào snapshot (mặc định có copy)",
    )
    parser.add_argument(
        "--expected-ids-file",
        type=Path,
        default=None,
        help="File JSON list hoặc text (mỗi dòng 1 arxiv_id) để kiểm membership M1",
    )
    parser.add_argument(
        "--require-elements",
        action="store_true",
        help="Fail nếu không có/nội dung elements (production; mặc định chỉ degraded warning)",
    )
    parser.add_argument(
        "--staging-dir",
        type=Path,
        default=None,
        help="Thư mục staging (nên ở local) rồi copy/verify sang output; phải rỗng",
    )
    args = parser.parse_args()

    print("=================================================================")
    print("      QUY TRÌNH CHUẨN BỊ DỮ LIỆU HUẤN LUYỆN (MILESTONE 3)       ")
    print("=================================================================")
    
    summary = run_preparation_pipeline(
        tables_dir=args.tables_dir,
        labels_dir=args.labels_dir,
        k=args.k,
        seed=args.seed,
        demo=args.demo,
        max_auto=args.max_auto,
        elements_path=args.elements_path,
        elements_zip=args.elements_zip,
        prepared_dataset_dir=args.prepared_dataset_dir,
        overwrite=args.overwrite,
        n_publications_total=args.n_publications_total,
        expected_publication_ids=(
            _read_expected_ids(args.expected_ids_file)
            if args.expected_ids_file is not None
            else None
        ),
        require_elements=args.require_elements,
        staging_dir=args.staging_dir,
        archive_sources=args.archive_sources,
        m2_manifest_path=args.m2_manifest,
    )

    print("\n>>> BÁO CÁO BÀN GIAO DỮ LIỆU:")
    print(f"- Số lượng đặc trưng: {len(summary['feature_names'])} features")
    print(f"  {summary['feature_names']}")
    print(f"- Tập Train: {summary['splits']['train']['n_pairs']} cặp ({summary['splits']['train']['n_positives']} positive, {summary['splits']['train']['n_negatives']} negative)")
    print(f"- Tập Valid: {summary['splits']['valid']['n_pairs']} cặp ({summary['splits']['valid']['n_positives']} positive, {summary['splits']['valid']['n_negatives']} negative)")
    print(f"- Tập Test : {summary['splits']['test']['n_pairs']} cặp ({summary['splits']['test']['n_positives']} positive, {summary['splits']['test']['n_negatives']} negative)")
    print("\n>>> CÁC FILE ĐÃ XUẤT ĐỂ ĐƯA VÀO HUẤN LUYỆN:")
    for f in summary["exported_files"]:
        print(f"  [x] {f}")
    print("=================================================================\n")


if __name__ == "__main__":
    main()
