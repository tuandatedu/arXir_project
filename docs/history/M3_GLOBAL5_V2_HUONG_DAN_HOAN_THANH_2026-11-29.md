# Hướng dẫn chốt Machine Learning & Evaluation trên toàn bộ 5 Range M3 mới nhất

**Ngày đối chiếu nguồn:** 29/11/2026. **Phạm vi:** phần việc ML & Evaluation của nhóm. Không yêu cầu làm lại M1/M2 hoặc sáu bảng Hugging Face do thành viên khác phụ trách.

## 0. Kết quả audit đáng chú ý

Thư mục Drive người làm dữ liệu M3 vừa cập nhật: [M3_matching](https://drive.google.com/drive/folders/1e6v_Qv02GwOue_-pE-7kdhzCTy7xMKfj), có cả **range_1 ... range_5**, mỗi range đủ `prepared_dataset`, `labels`, `tables`. Mỗi `prepared_dataset` có `dataset_pairs.parquet`, `train_pairs.parquet`, `valid_pairs.parquet`, `test_pairs.parquet`, `dataset_report.json`, ảnh phân phối đặc trưng.

| Range | `dataset_pairs.parquet` mới (bytes) | Tổng candidate pairs | Resolved queries | Unknown (excluded from pairs) | GT ngoài pool |
|---|---:|---:|---:|---:|---:|
| R1 | 41.481.039 | 4.193.485 | 142.240 | 1.971 | 1 |
| R2 | 45.986.092 | 4.616.907 | 164.534 | 1.109 | 0 |
| R3 | 48.146.653 | 4.907.963 | 163.380 | 1.787 | 0 |
| R4 | 43.980.254 | 4.472.722 | 155.029 | 927 | 0 |
| R5 | 51.651.944 | 5.233.949 | 170.542 | 1.379 | 0 |
| **Tổng** | — | **23.425.026** | **795.725** | **7.173** | **1** |

Số liệu này được đọc từ 5 `dataset_report.json` trong đúng 5 thư mục Drive mới. **Không sử dụng số liệu old Global5 790.862 queries cho bản dữ liệu này.**

Global5 đã chạy trước đây dùng **23.231.146 pairs, 790.862 queries** và đã có `predictions.parquet` SHA256 PASS. Đó là một snapshot khác. Không đè hoặc xóa đầu ra cũ.

## 1. Chỉ tải năm file `dataset_pairs.parquet` mới (không cần tải riêng 15 file split)

Tải từng file trực tiếp từ Drive vào máy, giữ nguyên filename:

- [R1 — dataset_pairs.parquet](https://drive.google.com/file/d/13MCZNZ50xt872vQCLs2-IGZIwGZlTdPK/view)
- [R2 — dataset_pairs.parquet](https://drive.google.com/file/d/1mvQtesxHK4EsrfIEsjPYtmVbpf-Lhlln/view)
- [R3 — dataset_pairs.parquet](https://drive.google.com/file/d/1eROF7VOO8O5YZ4JHSk5PhKV186NoT1Hu/view)
- [R4 — dataset_pairs.parquet](https://drive.google.com/file/d/1pcKTKpothlGJ7SjOpffl3Jhb2uWCJf83/view)
- [R5 — dataset_pairs.parquet](https://drive.google.com/file/d/1AYFE6whHXHABO4Um1pQLq9bQ5r7wkpx/view)

Đặt lần lượt vào:

```text
C:\1_HDD\IntroDS_M3\arXir_project_ML\data\m3\global5_input_v2\range_1\dataset_pairs.parquet
C:\1_HDD\IntroDS_M3\arXir_project_ML\data\m3\global5_input_v2\range_2\dataset_pairs.parquet
C:\1_HDD\IntroDS_M3\arXir_project_ML\data\m3\global5_input_v2\range_3\dataset_pairs.parquet
C:\1_HDD\IntroDS_M3\arXir_project_ML\data\m3\global5_input_v2\range_4\dataset_pairs.parquet
C:\1_HDD\IntroDS_M3\arXir_project_ML\data\m3\global5_input_v2\range_5\dataset_pairs.parquet
```

**Không chép đè** vào `data/m3/global5_input/` vì đó là dữ liệu của thí nghiệm cũ. Nếu file Drive mới được thay đổi sau 29/11, script chủ động dừng và yêu cầu kiểm tra phiên bản, không tự gán nhãn lại.

## 2. Đặt ba file điều phối vào thư mục gốc của repo

- `M3_GLOBAL5_V2_FREEZE_INPUTS_AND_PATCH.py`: quét năm Parquet mới, khóa SHA256 và split theo publication, tạo bản sao V2 của script Prepare/Train. **Không train hoặc đọc Test scores**.
- `M3_GLOBAL5_V2_RUN.ps1`: điều phối sáu bước trên Windows, sử dụng logic GitHub `scripts/m3_global5` đã có; không sửa code gốc.
- `M3_GLOBAL5_V2_HANDOFF_AUDIT.py`: đối chiếu nguồn/model/split/predictions cuối, không tính lại điểm Test.

Cần nhánh GitHub `M3-model` đã pull về máy. Cài dependencies nếu chưa có:

```powershell
python -m pip install -r .\requirements-m3-global5.txt
```

## 3. Chạy từng pha, giữ nguyên giao thức

Chạy tại thư mục gốc repository, với `.venv` được kích hoạt. **Không dùng `-Phase all` khi chưa kiểm tra nguồn tải về.**

### Pha 1 — Freeze nguồn và split mới

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase freeze
```

Pha này kiểm tra **kích thước, số pair, số query** đúng năm báo cáo Drive, rồi tạo:

```text
configs/m3_global5_v2/global5_publication_split_v2.csv
configs/m3_global5_v2/global5_split_manifest_v2.json
scripts/m3_global5_v2/M3_GLOBAL5_PREPARE_V2.py
scripts/m3_global5_v2/M3_GLOBAL5_TRAIN_VALIDATE_V2.py
```

Điều kiện bảo vệ: **giữ nguyên bốn publication holdout** (`2604.00125`, `2604.03553` cho Valid; `2604.01323`, `2603.18656` cho Test), vốn đã được chọn trước khi đánh giá Global5 cũ. Không chọn holdout mới dựa trên MRR.

Nếu bất kỳ publication holdout nào không còn trong dữ liệu Drive mới, hoặc có label-origin khác, script **dừng**. Không tự ý đổi holdout vì deadline.

### Pha 2 — Repartition toàn bộ năm Range

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase prepare
```

Tạo `outputs/global5_prepared_v2_01/` và manifest mới. Điều kiện: toàn bộ 5 Range, publication không giao nhau giữa Train/Valid/Test, không sửa dataset source.

### Pha 3 — Train/Validation trên dữ liệu mới

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase train -NumThreads 4
```

Sử dụng lại mô hình **LR13 Primary** và **LightGBM13 comparator**; B1/B2 là baseline. Tạo `outputs/global5_models_v2_01/` và `global5_pretest_model_lock.json` trước Test. Không chuyển primary dựa vào Validation/Test lúc này, vì LR13 đã được chọn trong giao thức trước đó.

### Pha 4 — Test một lần sau khi khóa mô hình

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase test
```

Tạo `outputs/global5_test_v2_01/`. **Không chọn lại model/hyperparameter sau Test.** VÌ bốn holdout IDs đã từng được đánh giá ở Global5 cũ, báo cáo phải ghi rõ đây không phải lần đầu con người nhìn thấy các publication này, dù đây là snapshot dữ liệu mới.

### Pha 5 — Xuất predictions cuối cho toàn bộ 5 Range

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase export
```

Tạo `outputs/global5_predictions_v2_01/predictions.parquet` với 9 cột `arxiv_id, partition, citation_key, groundtruth_arxiv_id, cand_1..cand_5`. Kỳ vọng **795.725 rows** nếu snapshot mới được giữ nguyên. Có manifest SHA256 mới và `known_gt_outside_pool.csv`.

### Pha 6 — Audit/read-only bàn giao ML

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase audit
```

Kiểm tra SHA256 cả năm nguồn, prepared Train/Valid/Test, hai model, predictions; xác nhận tất cả query duy nhất và đúng phân vùng; kiểm tra đủ báo cáo ngoại lệ. Không mở Test để tính MRR lần nữa.

Nếu PASS, gửi bộ bàn giao cho người phụ trách Hugging Face: 

```text
outputs/global5_predictions_v2_01/predictions.parquet
outputs/global5_predictions_v2_01/global5_predictions_manifest.json
outputs/global5_predictions_v2_01/known_gt_outside_pool.csv
outputs/global5_test_v2_01/global5_test_metrics.json
outputs/global5_models_v2_01/global5_pretest_model_lock.json
outputs/global5_handoff_audit_v2_01/HANDOFF_GLOBAL5_V2.json
```

## 4. Điểm giới hạn cần viết vào REPORT

- Đề tài chỉ xếp hạng Top-5 trên candidate pool của từng publication; GT-null đóng góp 0 vào strict MRR@5, **không** có mô hình abstention/no-match riêng.
- `unknown` trong dataset_report M3 mới không đồng nghĩa `no_match` và được loại khỏi data pairs theo data owner; không tự sửa nhãn.
- Ground Truth Automatic có thể được tạo theo DOI-first / Title-Author-Year heuristic, vì vậy không được tuyên bố labels đều là manually adjudicated.
- Tổng số MRR@5 có thể giảm khi nhiều GT-null; luôn báo cáo thêm positive-only MRR và số query thực sự có positive.
- LightGBM là đối chứng phi tuyến, không cần cố làm nó vượt LR13 mới được xem là hoàn thành.
- Đây là một lần chạy mới trên snapshot M3 đã cập nhật. **Không dùng kết quả Test V1 để chọn lại feature/model**.

## 5. Trạng thái công việc

Đã xác minh: bộ dữ liệu M3 mới R1..R5 trên Drive; repository GitHub `M3-model` có ba script Global5 gốc; LR13/LGBM13 và predictions Global5 V1 đã có kết quả khóa và audit PASS; code V2 để khóa nguồn/chuẩn bị/huấn luyện/đánh giá/xuất kết quả đã được tạo.

**Chưa thực thi:** Train + Test + Export V2 trên đúng 5 Parquet mới, vì các file Drive 200+ MB chưa nằm trong máy người dùng ở đường dẫn `global5_input_v2` khi trợ lý phân tích. Không được đánh dấu các bước này PASS trước khi có log thực tế.
