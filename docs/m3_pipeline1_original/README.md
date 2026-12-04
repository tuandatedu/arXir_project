# M3 Pipeline 1 — Original arXiv-only

Pipeline dùng 14 feature của M3, gồm `doi_match`, để huấn luyện LR14 (Logistic Regression) và LightGBM14. LR14 là mô hình chính được định trước. B1 dùng độ tương đồng tiêu đề Levenshtein. B2 kết hợp điểm tiêu đề, tác giả và năm theo trọng số 0,7 / 0,2 / 0,1.

## Đầu vào

- Mỗi thư mục `range_1` đến `range_5` chứa `dataset_pairs.parquet`, `dataset_report.json` và `references.json` từ cùng snapshot Drive M3.
- `drive_sources.json` có object `ranges` với các khóa `R1` đến `R5`. Mỗi khóa có `pairs`, `report`, `reference` (mỗi mục gồm `sha256`, `size_bytes`) và `manual_files` (danh sách object có khóa `publication`).
- `automatic_publications.json` ánh xạ từng `R1` đến `R5` sang danh sách arXiv ID có file nhãn Auto.
- Để tái lập split của run bàn giao, lấy thêm `publication_split.csv` từ artifact đã khóa. Cột `past_evaluation` lưu trạng thái đánh giá trước đã tổng hợp từ các ledger lịch sử. Hai ledger V2/V3 riêng lẻ chỉ cần thiết khi muốn dựng lại provenance từ các nguồn lịch sử ban đầu.
- Môi trường đã kiểm chứng là Windows x64 và CPython 3.13.16. Chạy từ thư mục gốc repository và cài các phiên bản đã dùng bằng các lệnh dưới đây. Nếu chạy trên Linux, cài thêm `psutil` để trình kiểm tra đọc được RAM khả dụng trước full training. Lần chạy đã khóa sử dụng bốn luồng CPU.

```powershell
py -3.13 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements-m3-ml-tested.txt rapidfuzz==3.14.6 threadpoolctl==3.8.0
if ($LASTEXITCODE) { throw 'Không cài được môi trường Pipeline 1' }
```

## Tái lập từ checkout mới

Đặt snapshot năm Range vào `$source` và trỏ `$frozenSplit` tới bản CSV chính thức của run `original_lr14_20261204_01`. Đoạn lệnh sau chuyển cột trạng thái lịch sử thành đầu vào của Prepare, sau đó đối chiếu SHA-256 của toàn bộ split vừa tạo trước khi cho phép huấn luyện. Có thể đặt thư mục nguồn và CSV ở ngoài repository.

```powershell
$source = 'data/m3/pipeline1_original_inputs_20261204'
$frozenSplit = 'D:\artifacts\original_lr14_20261204_01\publication_split.csv'
$qa = "$source/source_audit_new.json"
$run = 'outputs/m3_ml_original/original_lr14_reproduction'
$py = '.\.venv\Scripts\python.exe'
$expectedSplit = '2d78753932b545455c73f0e800714ebd23524eae0367899d9491707d37ce9524'
$history = Join-Path $env:TEMP ("m3_original_history_{0}.csv" -f [guid]::NewGuid())

if ((Get-FileHash -LiteralPath $frozenSplit -Algorithm SHA256).Hash -ne $expectedSplit) {
    throw 'Checksum của split nguồn không khớp'
}
$past = @{ test = 'test'; validation_or_diagnostic = 'valid'; not_found = 'train' }
Import-Csv -LiteralPath $frozenSplit | ForEach-Object {
    [pscustomobject]@{ arxiv_id = $_.arxiv_id; partition = $past[$_.past_evaluation] }
} | Export-Csv -LiteralPath $history -NoTypeInformation -Encoding UTF8

& $py -B -m src.m3_matching.ml_original --phase check --input-dir $source --source-audit $qa
if ($LASTEXITCODE) { throw 'QA nguồn thất bại' }
& $py -B -m src.m3_matching.ml_original --phase prepare --input-dir $source --source-audit $qa --run-dir $run --history-ledger $history
if ($LASTEXITCODE) { throw 'Prepare thất bại' }
if ((Get-FileHash -LiteralPath "$run/publication_split.csv" -Algorithm SHA256).Hash -ne $expectedSplit) {
    throw 'Split tái lập không khớp split đã khóa'
}

foreach ($phase in 'train', 'test', 'export', 'audit') {
    & $py -B -m src.m3_matching.ml_original --phase $phase --run-dir $run --input-dir $source
    if ($LASTEXITCODE) { throw "Pipeline dừng ở bước $phase" }
}
```

Prepare yêu cầu thư mục run mới và ghi SHA-256 cho dữ liệu, source code và split. Dùng cùng checkout từ Prepare đến Audit vì các bước sau kiểm tra lại checksum source code. [Runner PowerShell](../../run_m3_pipeline1_original.ps1) nhận các tham số tương ứng, gồm `-Phase`, `-InputDir`, `-SourceAudit`, `-RunDir` và `-HistoryLedger`. Có thể xem tham số của entrypoint Python bằng `python -m src.m3_matching.ml_original --help`.

Validation và Test mỗi tập có một publication Manual và một Auto từ từng Range. MRR@5 tính trên truy vấn có đúng một Positive trong candidate pool. Positive sau hạng 5 đóng góp 0. Khóa LR14 và LightGBM14 sau Validation. Bước Test tạo dấu mốc mở Test một lần cho run, trước khi đọc file Test. Bước Export sử dụng bảng thứ hạng đã lưu cho Validation và Test.

Kết quả gồm `publication_split.csv`, các manifest, `models/`, `test/`, một Parquet Predictions chung, năm phần tách theo Range và `audit.json`. Predictions có đúng chín cột và một dòng cho mỗi query có candidate pairs. Với ít hơn năm ứng viên, các vị trí còn lại là null. Query thiếu candidate pairs được ghi nhận trong báo cáo nguồn và nằm ngoài độ phủ của run.
