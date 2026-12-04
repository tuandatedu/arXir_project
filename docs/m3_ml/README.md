# Milestone 3 — Reference Matching: Machine Learning & Evaluation

Đây là hướng dẫn kỹ thuật của **một implementation chính thức**, package
`src.m3_matching.ml`, runner `run_m3_ml.ps1`. [README M3](../../src/m3_matching/README.md)
trình bày toàn milestone; [bộ bàn giao](../../submission/m3_ml/README.md) chứa
một bộ kết quả đã khóa. Đây là đổi tên/đường dẫn, không phải thí nghiệm mới.

## Phân công và input

Người 1 phụ trách Cleaning, Manual/Automatic Labeling, Feature Engineering,
candidate pairs và split nguồn. Phần ML tiếp nhận năm full
`dataset_pairs.parquet` đã khóa, không tính lại features, đổi nhãn hay pool.
Không dùng năm Train-only Parquets vì chúng thiếu holdouts của split cũ.

Một row là một cặp BibTeX–reference trong cùng publication. Query key
`(arxiv_id,citation_key)` chỉ dùng định danh/gom nhóm. Label là 0/1; tối đa
một Positive/query. Chỉ references có arXiv ID trong pool M1 được làm candidate.

Nguồn có 14 features, model dùng đúng 13 cột số theo thứ tự:

```text
title_levenshtein, title_token_sort, title_token_set, title_jaccard,
title_exact, title_len_diff_ratio, author_jaccard, author_first_match,
author_any_match, year_diff, year_exact, year_missing, cite_count
```

Loại `doi_match` vì automatic GT có thể dùng DOI-first matching. Đây không
chứng minh GT độc lập: rule gán nhãn còn có thể dùng title/author/year.
IDs, citation keys, `label` và GT không là scoring features.

## Models và xếp hạng

Đây là **pointwise binary classification**: ước lượng xác suất khớp cho từng
pair, rồi chuyển thành ranking trong mỗi query. `predict_proba` lấy class 1,
gom nhóm và xếp giảm dần; khi đồng điểm giữ thứ tự pair gốc, không dùng GT
để phá hòa. Export giữ tối đa 5 candidates bằng `heapq`, tuple
`(score,-original_order,ref_id)`; trạng thái query được giữ qua batch boundary.
Không boost DOI hoặc chọn lại model dựa trên Test.

| Phương pháp | Cách dùng |
| --- | --- |
| B1 | `title_levenshtein`, không train. |
| B2 | `0.7*title_levenshtein + 0.2*author_jaccard + 0.1*year_exact`, trọng số cố định, không train. |
| LR13, primary | StandardScaler → LogisticRegression; `solver=lbfgs`, `max_iter=1000`, `class_weight=None`, `random_state=42`. Chốt primary trước Test. |
| LightGBM13, đối chứng | Binary GBDT, 300 trees, `learning_rate=0.05`, `num_leaves=31`, `min_child_samples=100`, `reg_lambda=1.0`, `class_weight=None`, `random_state=42`, `deterministic=True`, `force_col_wise=True`. Không scaler; mặc định 4 threads. |

Prepare dùng PyArrow `iter_batches`, mặc định 75.000 rows. Trainer cache Train
thành `numpy.memmap` float32, labels int8; scaler `partial_fit` chỉ từ Train,
mặc định 100.000 rows/batch. LightGBM fit trên dữ liệu chưa scale, sau đó transform
memmap để fit LR; saved Pipeline áp dụng đúng scaler khi inference. Đây giảm
nhu cầu full pandas frame, không cam kết sklearn không copy/cấp phát RAM nội bộ.

Validation dùng cùng query/pool cho cả bốn phương pháp và NumPy stable sort.
`evaluate_export.py` import trực tiếp helpers từ `train_validate.py`; không
có trainer thứ hai hoặc wrapper cho source cũ.

## Split và khóa checksum

[CSV split](../../configs/m3_ml/publication_split.csv) và
[manifest](../../configs/m3_ml/split_manifest.json) giữ nguyên byte, không đổi
holdouts hoặc chọn lại theo kết quả. Mọi query/pair của một publication ở cùng
partition. Split SHA256:
`95daea87143e14fd3d7011abf82fa9d144e4ad31c6d596741f4a4fd68905ef51`.

| Partition | Publications | Pairs | Queries |
| --- | ---: | ---: | ---: |
| Train | 18.638 | 23.392.306 | 795.423 |
| Validation | 2 | 28.208 | 248 |
| Test | 2 | 4.512 | 54 |
| Tổng | 18.642 | 23.425.026 | 795.725 |

Validation: `2604.00125` manual + `2604.03553` auto. Test: `2604.01323` manual +
`2603.18656` auto. Prepare kiểm cả năm SHA trước tạo output, rồi kiểm hash lại
sau khi đọc mỗi nguồn. Trainer chỉ đọc Train/Valid và khóa hashes/features/
primary trước Test. Test/Export kiểm split, dataset và model hashes trước nạp
joblib; chỉ nạp model do nhóm tạo.

Tên protocol, JSON keys và filenames `global5_*` bên trong artifacts cũ là
**provenance**, được giữ nguyên để không đổi checksum. Chúng không là tên
module đang nộp. JSON có paths Windows tuyệt đối của máy chạy; không sửa chúng.
Prepare nhận năm paths qua CLI. Audit nhận dirs thực tế và `--source-dir` để
override paths nguồn lịch sử khi chuyển máy, vẫn kiểm cùng SHA/size.

## Cài đặt và tái lập từ checkout mới

Clone đầy đủ lịch sử Git để kiểm được bằng chứng Test đã xem trước đây. Từ root:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-m3-ml.txt
# Hoặc khớp môi trường kiểm thử CPython 3.13.16/Windows:
# .\.venv\Scripts\python.exe -m pip install -r requirements-m3-ml-tested.txt
```

Hai requirements được đổi tên nguyên byte; file pin ghi môi trường kiểm thử,
không khẳng định mọi run huấn luyện lịch sử có cùng toàn bộ versions.
Chủ dữ liệu cung cấp năm file đúng URL/size/SHA trong manifest, đặt vào:

```text
data/m3/inputs/range_1/dataset_pairs.parquet
data/m3/inputs/range_2/dataset_pairs.parquet
data/m3/inputs/range_3/dataset_pairs.parquet
data/m3/inputs/range_4/dataset_pairs.parquet
data/m3/inputs/range_5/dataset_pairs.parquet
```

Input không có trong Git. Có thể giữ nguyên vị trí nguồn ở máy cũ và truyền
`-InputDir` là root chứa năm `range_*`; không cần sao chép hay đổi dữ liệu.

```powershell
.\run_m3_ml.ps1 -Phase check
.\run_m3_ml.ps1 -Phase all -RunId run_01 -DryRun
# Các phase sau thực sự train/evaluate, chỉ chạy khi cần tái lập:
.\run_m3_ml.ps1 -Phase prepare -RunId run_01
.\run_m3_ml.ps1 -Phase train   -RunId run_01
.\run_m3_ml.ps1 -Phase test    -RunId run_01
.\run_m3_ml.ps1 -Phase export  -RunId run_01
.\run_m3_ml.ps1 -Phase audit   -RunId run_01
```

Runner mặc định `check`, RunId `final`; ưu tiên Python trong `.venv`. `train`
bao gồm Validation/B1/B2 và pre-Test lock. `all` gọi đúng Prepare → Train/Valid
→ Test → Export → Audit, kiểm cả năm output chưa tồn tại trước khi bắt đầu.
Không ghi đè run đã PASS; chọn RunId mới. DryRun chỉ in lệnh, không xác nhận
input. Nếu PowerShell chặn script, dùng riêng tiến trình:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_m3_ml.ps1 -Phase check
```

Outputs mới nằm ở `outputs/m3_ml/<RunId>/{prepared,models,test,predictions,audit}`.
Không chạy hai process vào cùng output. Không train hoặc tính lại Test trong
đợt archive/đổi tên này. Nếu audit lại run đã có, chọn report directory mới:

```powershell
.\run_m3_ml.ps1 -Phase audit -RunId run_01 -AuditReportDir .\outputs\m3_ml\verification_02\audit
```

Modules canonical, đều có `--help`:

```powershell
.\.venv\Scripts\python.exe -B -m src.m3_matching.ml.prepare --help
.\.venv\Scripts\python.exe -B -m src.m3_matching.ml.train_validate --help
.\.venv\Scripts\python.exe -B -m src.m3_matching.ml.evaluate_export --help
.\.venv\Scripts\python.exe -B -m src.m3_matching.ml.audit --help
```

`src.m3_matching.run_m3` vẫn là khung tích hợp của upstream, không là entrypoint ML.

## Bộ kết quả chính thức và giới hạn

[submission/m3_ml](../../submission/m3_ml/README.md) là bộ bàn giao duy nhất.
Tên JSON thân thiện là alias nguyên byte, không phải kết quả tính lại:

| File | Nội dung |
| --- | --- |
| [model_lock.json](../../submission/m3_ml/model_lock.json) | Validation metrics, primary trước Test, feature order và hai model hashes. |
| [test_metrics.json](../../submission/m3_ml/test_metrics.json) | Test metrics thật của bốn phương pháp. |
| [prepared_manifest.json](../../submission/m3_ml/prepared_manifest.json) | Nguồn, pairs/query counts và hashes từng partition. |
| [predictions_manifest.json](../../submission/m3_ml/predictions_manifest.json) | Rows, schema, model/split/predictions hashes. |
| [handoff_audit.json](../../submission/m3_ml/handoff_audit.json) | PASS của run gốc; không thay thế bằng report mới. |
| [artifact_index.json](../../submission/m3_ml/artifact_index.json) | Mapping file/hash và paths gốc; Parquet/joblib bàn giao riêng. |

Các điểm dưới đây thuộc run V2 đã khóa và giữ nguyên theo quy ước lịch sử.

| Phương pháp | Validation MRR@5 lịch sử | Test MRR@5 lịch sử |
| --- | ---: | ---: |
| B1 | 0.582661 | 0.833333 |
| B2 | 0.585685 | 0.833333 |
| LR13 | **0.588710** | 0.833333 |
| LightGBM13 | 0.586694 | 0.833333 |

Validation có 248 queries: 146 Positive, 102 GT-null. Test có 54 queries: 45
Positive, 9 GT-null. LR13 nhỉnh hơn B2 khoảng 0.003024 trên Validation; không có
bằng chứng LR13 vượt baseline trên Test theo báo cáo V2 đã khóa.

Run mới xuất duy nhất `mrr_at_5` cho từng phương pháp. Mẫu số là
`matching_queries`, gồm các query có đúng một cặp dương trong candidate pool.
Match ngoài Top-5 nhận RR bằng 0. Query không có match hợp lệ bị loại và mẫu
số rỗng cho `null`. Với V3, macro phụ chỉ lấy publication có ít nhất một
matching query. [QA Milestone 3, STT 4](https://docs.google.com/spreadsheets/d/11UDWf52DitCDrV386WkYK0ZySqTGQSCRnEwQ37u9uyQ/edit?gid=1061532440&range=A5:C5)

Các bộ đếm trong `evaluation_scope` của báo cáo chuẩn bị dữ liệu phục vụ
audit độ phủ. ML xác định `matching_queries` trực tiếp từ nhãn cặp và GT.
Audit V3 gọi `src.m3_matching.ml_v3.verify_metrics` để đối chiếu JSON của
run mới với các CSV query đã lưu. Verifier không đọc Parquet hay nạp model.

LR13 xuất 795.725 rows Top-5. Schema 9 cột: `arxiv_id,partition,citation_key,
groundtruth_arxiv_id,cand_1,cand_2,cand_3,cand_4,cand_5`; GT/candidates nullable,
partition dictionary/string, không trùng candidates và null padding ở cuối.
Một known GT ngoài pool giữ nguyên, không gán lại nhãn.

- Test publications đã được xem trong thí nghiệm lịch sử; không phải blind
  holdout mới. [Provenance](../../submission/m3_ml/provenance.json) ghi commit,
  hashes và paths bằng chứng trong Git/archive; test đọc Git objects để xác minh.
- Nguồn nhãn của 120 Train publications còn cần đối chiếu. Automatic GT có
  thể phụ thuộc metadata; bỏ DOI feature không loại hết label bias.
- Snapshot có 1 manual + 1 auto ở mỗi holdout; nhóm cần đối chiếu quota theo `k`.
- Mô hình xếp hạng ứng viên và chưa có cơ chế abstention. GT-null được báo riêng.
- [Hugging Face checklist](../huggingface/README.md): chỉ predictions là bảng
  ML cần tích hợp; chưa tuyên bố đã publish đủ sáu configs.

Tái lập cùng source/protocol không bảo đảm byte joblib/Parquet giống nhau trên
mọi OS/version. Original outputs/model vẫn giữ tại vị trí gốc trên máy chạy;
run mới có hashes riêng, không sửa frozen lock để ép khớp.

## Kiểm thử và archive

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_m3_matching.py tests/test_m3_doi.py tests/test_m3_ml_metrics.py tests/test_m3_ml_contract.py -q -p no:cacheprovider
git diff --check
```

Tests dùng fixtures/Dummy model, không train full hoặc tính lại Test thật.
Ngoài contracts cũ còn kiểm portable source root và audit fail trước ghi report
khi nguồn sai hash. [MERGE_READINESS](../../MERGE_READINESS.md) ghi kiểm chứng,
renames và nơi lưu ZIP ngoài repository. Khôi phục ZIP vào thư mục trống riêng;
manifest mỗi ZIP ghi path/size/SHA/commit. Không ghi đè bản nộp hay artifacts đã khóa.
