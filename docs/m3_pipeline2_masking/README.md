# M3 Pipeline 2 — Metadata Masking

`mixed_single_field_50pct` dùng hai byte SHA-256 của khóa query và seed 42 để chọn khoảng nửa số query và một nhóm metadata BibTeX. Một query dùng cùng nhóm cho mọi candidate. Chính sách nằm trong [masking_policy.json](../../configs/m3_pipeline2_masking/masking_policy.json). Xem [bản đồ workspace](../m3_pipeline_index.md).

## Đầu vào

- Snapshot Pipeline 1 đã xác minh gồm 5 Range, `drive_sources.json` và `source_audit_verified.json`. Giữ nguyên Parquet và candidate pool.
- Mỗi `range_N` của thư mục metadata bổ sung chứa `bibtex.json` cùng metadata SHA-256 trong `drive_metadata.json`. `references.json` được đọc tại chỗ từ snapshot Pipeline 1. `references_raw_response.json` có thể cung cấp thêm bằng chứng độc lập cho DOI reference. Khi không có bảng bổ sung, Gate A chỉ so DOI ở trường hợp xác định được từ DOI BibTeX thiếu hoặc từ thao tác mask DOI.
- Run Pipeline 1 đã khóa, gồm split, prepared pairs, các manifest và CSV xếp hạng để so sánh. Chỉ số Test Original được đọc từ artifact đã khóa.
- Windows x64, Python 3.13, `pip install -r requirements-m3-ml-tested.txt rapidfuzz==3.14.6 threadpoolctl==3.8.0`. Cần RAM trống tối thiểu 3,5 GiB trước full Train.

## Chạy trong checkout mới

```powershell
$src = 'data/m3/pipeline1_original_inputs_20261204'
$meta = 'data/m3/pipeline2_masking_metadata_20261204'
$base = 'outputs/m3_ml_original/original_lr14_20261204_01'
$run = 'outputs/m3_ml_masking/masking_reproduction_01'
$qa = "$meta/preflight_reproduction_01.json"
$policy = 'configs/m3_pipeline2_masking/masking_policy.json'
$python = '.\.venv\Scripts\python.exe'
$inputs = @{
    InputDir = $src; MetadataDir = $meta; BaselineRun = $base
    Policy = $policy; Report = $qa; PythonExe = $python
}
& .\run_m3_pipeline2_masking.ps1 -Phase check @inputs
if ($LASTEXITCODE) { throw 'Gate A thất bại' }
& .\run_m3_pipeline2_masking.ps1 -Phase all -RunDir $run @inputs
if ($LASTEXITCODE) { throw 'Pipeline dừng tại gate đầu tiên lỗi' }
```

Nếu PowerShell chặn script, gọi trực tiếp `python -m src.m3_matching.ml_masking --help`. Các phase `prepare`, `train`, `test`, `export`, `audit` chạy tuần tự với thư mục run mới. Dùng cùng source code từ Prepare đến Audit vì các bước kiểm lại SHA-256. `--fixture` dành cho dữ liệu giả lập và bị giới hạn kích thước.

Prepare đọc các partition Original theo batch, tạo masked Parquet và ledger với nhóm mask cùng cờ feature thực sự đổi. Model dùng cùng 14 feature và cấu hình LR14/LightGBM14 của Original. LR14 là primary. Test chạy sau khi khóa Validation và model. MRR@5 dùng quy ước M3 chung trên query có một đáp án trong candidate pool.

Audit đối chiếu từng batch với Original đã khóa, tái tạo mask từ policy, giữ nguyên thứ tự ứng viên, kiểm tra Predictions chín cột và tính lại MRR@5 từ CSV đã lưu. `comparison_pipeline1.json` chứa delta MRR@5 theo phương pháp và phạm vi. Predictions Pipeline 2 chỉ dùng cho nghiên cứu.

## Kiểm thử

```powershell
$m3Tests = @(Get-ChildItem -Path tests -Filter 'test_m3_*.py' | Select-Object -ExpandProperty FullName)
& .\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_official_mrr.py @m3Tests
```

Kiểm tra preflight có đủ năm Range và policy/split khớp checksum. Smoke test xác nhận một mask cho mọi pair của query, sentinel đúng, thứ tự và nhãn không đổi. Chỉ tiếp tục full run khi CLI và smoke đã PASS. Sau Test, kiểm tra `audit.json` và `predictions_manifest.json` trong thư mục run.
