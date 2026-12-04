# M3 Pipeline 3 — Expanded Candidate Pool

Pilot nghiên cứu chỉ chấm **315 query PL1 đã có GT arXiv hợp lệ trong Validation**. Dùng B1, B2, LR14 và LightGBM14 của PL1 cùng metadata gốc, rồi đo tác động khi thêm ứng viên S2 cùng publication. Các ứng viên S2 có nhãn trống, với trạng thái `unverified`. MRR@5 của cohort này đo thứ hạng GT arXiv đã biết.

Hai model PL1, split, manifest và CSV Validation phải khớp checksum. Pilot dùng SHA-256 dữ liệu đã ghi trong Gate A và kiểm tra kích thước/mtime trước và sau khi truy cập. Bộ trích chỉ giải mã record của 10 publication Validation. Nó yêu cầu định dạng JSON xuất đã xác minh, với `arxiv_id` ở đầu mỗi record.

## Quy tắc trước scoring

Pool giữ nguyên thứ tự arXiv, nối thêm các `s2:<paperId>` theo thứ tự từ điển. S2 ID có arXiv claim, DOI hoặc S2 trùng ứng viên arXiv, DOI chung giữa nhiều S2, title chuẩn hóa trùng, hoặc title gần trùng với cùng tác giả đầu và năm sẽ bị loại/cách ly. Các dòng S2 trùng hệt hồ sơ chuẩn hóa được gộp. Xung đột ID trùng có hồ sơ khác nhau được cách ly. Kiểm tra alias trong cùng publication, theo [policy](../../configs/m3_pipeline3_expanded/protocol.json). Alias liên publication chưa được kết luận từ pilot này.

## Chạy

Từ repository có artifact Gate A và PL1 đã khóa, dùng môi trường Python đã kiểm chứng trong [README PL1](../m3_pipeline1_original/README.md).

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B -m pytest -q -p no:cacheprovider tests/test_m3_expanded_pilot.py tests/test_official_mrr.py
if ($LASTEXITCODE) { throw 'Pilot tests failed' }
& $py -B -m src.m3_matching.ml_expanded --out outputs/m3_ml_expanded/pilot_valid_20261204_01
```

Thư mục run phải mới. `report.json` chứa MRR@5, Hit@1, Hit@5, rank shift, tài nguyên và SHA-256. `alias_decisions.csv`, `valid_query_metrics.csv`, `valid_top5.csv` và `input_evidence.json` dùng để kiểm tra. Trạng thái BLOCKED yêu cầu kiểm tra nguyên nhân trước khi chạy tiếp. Đây là bảng xếp hạng nghiên cứu, tách với Predictions chính thức.

## Test một lần

`python -B -m src.m3_matching.ml_expanded.heldout` kiểm lại ba alias đã cách ly của pilot và khóa [giao thức Test](../../configs/m3_pipeline3_expanded/test_protocol.json) trước khi mở Parquet Test. Dùng đúng 245 query có GT arXiv, seed/split và quy tắc mở rộng cũ. Thư mục `outputs/m3_ml_expanded/test_r1_20261204_01/` luôn phải mới. Dấu mốc mở Test ngăn lần chạy thứ hai, kể cả khi lần đầu dừng giữa chừng.
