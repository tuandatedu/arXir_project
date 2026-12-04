# Bản đồ workspace Milestone 3

| Thành phần | Đường dẫn hiện có | Vai trò và sở hữu | Quy ước chỉnh sửa |
|---|---|---|---|
| Code dữ liệu và metric chung | `src/m3_matching/`, gồm `cleaning.py`, `features.py`, `mrr_metrics.py` | Chuẩn hóa, tính feature và MRR@5 của nhóm M3 | Dùng chung; giữ nguyên cho các thực nghiệm đã khóa. |
| Pipeline 1 Original | [Source](../src/m3_matching/ml_original), [runner](../run_m3_pipeline1_original.ps1), [README](m3_pipeline1_original/README.md) | Baseline LR14 và LightGBM14 của nhóm Model, commit `d294e925` | Giữ nguyên vị trí và nội dung. |
| Snapshot dùng chung | `data/m3/pipeline1_original_inputs_20261204/` | Năm Range, danh mục SHA-256 và QA nguồn. Khoảng 651 MB lúc kiểm kê. | Local, Git ignore. Các pipeline đọc tại chỗ. |
| Run Original | `outputs/m3_ml_original/original_lr14_20261204_01/` | 26 artifact đã khóa, khoảng 275 MB | Local, Git ignore. Dùng manifest và báo cáo để so sánh. |
| Lịch sử | `ml/`, `ml_v3/` dưới `src/m3_matching/`, `configs/m3_ml/`, `configs/m3_ml_v3/`, `data/m3/global5_input*`, `outputs/global5_*`, `outputs/m3_ml_v3*/`, `luu_tru/` | V2/V3, ledger, snapshot và bản sao lưu lịch sử. Riêng `outputs/m3_ml_v3/` khoảng 2,91 GB. | Giữ nguyên các mục tracked, ignored và untracked tại chỗ. |
| Kiểm thử | `tests/test_m3_*.py`, `tests/test_official_mrr.py` | Kiểm thử M3 và hợp đồng MRR@5 | Pipeline mới có bài kiểm thử riêng. |

## Đường dẫn cho thực nghiệm mới

| Pipeline | Source, config và tài liệu | Dữ liệu bổ sung và artifact |
|---|---|---|
| Pipeline 2 Metadata Masking | `src/m3_matching/ml_masking/`, `configs/m3_pipeline2_masking/`, `docs/m3_pipeline2_masking/` | Metadata có provenance trong `data/m3/pipeline2_masking_metadata_20261204/`. Mỗi run đạt preflight có thư mục riêng trong `outputs/m3_ml_masking/`. |
| Pipeline 3 Expanded | Chưa triển khai | Chưa cấp thư mục hay artifact. |

Các mục local đã có từ đầu đợt kiểm kê gồm `configs/m3_ml_v3/`, `run_m3_ml_v3_k5.ps1`, `src/m3_matching/ml_v3/prepare.py`, `thu/` và thay đổi xóa `src/m3_matching/README.pdf`. Chúng thuộc ngoài phạm vi tổ chức Pipeline 2.
