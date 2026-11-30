# Machine Learning & Evaluation — Global5 V2

Đây là phần mô hình của nhánh `M3-model`, dùng năm pair datasets đã khóa.
[README gốc](../../README.md) mô tả M1–M3; [statement](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/)
là nguồn yêu cầu. Chỉ phần Prepare theo split, models, evaluation, ranking và
handoff dưới đây thuộc phạm vi ML. [Cleaning, Labeling, Features và dataset gốc](../../src/m3_matching/README.md)
do thành viên dữ liệu phụ trách, xem code
[cleaning.py](../../src/m3_matching/cleaning.py),
[labelling.py](../../src/m3_matching/labelling.py),
[features.py](../../src/m3_matching/features.py).

## 1. Bài toán và input

Một row là một cặp `(BibTeX entry, reference)` trong **cùng publication**.
Query key là `(arxiv_id, citation_key)`; candidate là `ref_arxiv_id` có trong
pool M1 chính thức, không thêm reference thiếu arXiv ID. Label upstream là
0/1; mỗi query tối đa một Positive. GT null hoặc GT đã biết nhưng ngoài pool
có thể làm mọi pair trong query mang label 0; hai trạng thái này được đếm riêng.
Không tự tạo lại labels hoặc suy arXiv ID từ DOI/title trong phần ML.

Nguồn có 14 features, nhưng cả LR13 và LightGBM13 chỉ dùng 13, **theo đúng thứ tự**:

```text
title_levenshtein, title_token_sort, title_token_set, title_jaccard,
title_exact, title_len_diff_ratio, author_jaccard, author_first_match,
author_any_match, year_diff, year_exact, year_missing, cite_count
```

`doi_match` bị loại vì automatic GT có thể dùng DOI-first matching. Đây là
biện pháp tách một tín hiệu gán nhãn trực tiếp khỏi đầu vào model, **không chứng
minh GT độc lập hoàn toàn**: rule gán nhãn vẫn có thể dùng title/author/year.
Prepare chọn 13 cột có sẵn, không thay cách tính Features của thành viên khác.

Input: `data/m3/global5_input_v2/range_{1..5}/dataset_pairs.parquet`.
Các file full chứa `partition` cũ, metadata query/candidate/GT/label và features.
Không dùng năm Train-only Parquets: chúng thiếu holdouts của split cũ.
[Manifest](../../configs/m3_global5_v2/global5_split_manifest_v2.json) khóa size,
SHA256 và nguồn từng range; [CSV](../../configs/m3_global5_v2/global5_publication_split_v2.csv)
khóa partition của 18.642 publications. Source paths tuyệt đối trong manifest
là thông tin lịch sử; checksum mới là căn cứ khi chuyển máy.

## 2. Mô hình pointwise và cách thành ranking

Đây là **pointwise binary classification**: classifier học xác suất label 1
cho từng pair; không phải LambdaMART/listwise ranker. LR13 là primary được
chốt trước Test; LightGBM13 là đối chứng phi tuyến. Sau `predict_proba`, lấy
cột của class 1, gom `groupby(arxiv_id,citation_key)` rồi sắp score giảm dần.
Tie dùng **thứ tự pair gốc ổn định**, không dùng label/GT phá hòa.

| Thành phần | Cách dùng thực tế |
| --- | --- |
| PyArrow `iter_batches` | Prepare đọc từng batch, kiểm source memberships/old partition, labels, finite features, query liên tiếp và ref ID không trùng; không giữ full DataFrame hàng chục triệu rows. |
| `numpy.memmap` | Trainer cache Train thành mảng float32 trên đĩa và labels int8. Giảm việc nạp toàn bộ pandas frame; sklearn vẫn có thể cấp phát/copy nội bộ, không cam kết mọi bước out-of-core. |
| `StandardScaler` | `partial_fit` **chỉ trên Train** theo batch; transform memmap trước fit LR. Saved Pipeline dùng đúng scaler đó khi inference. Không fit lại trên Valid/Test. |
| Logistic Regression | `solver=lbfgs`, `max_iter=1000`, `class_weight=None`, `random_state=42`; mô hình chính LR13. Không tune lại trong đợt chuẩn hóa. |
| LightGBM13 | `LGBMClassifier`, binary GBDT, `n_estimators=300`, `learning_rate=0.05`, `num_leaves=31`, `min_child_samples=100`, `reg_lambda=1.0`, `class_weight=None`, `random_state=42`, `deterministic=True`, `force_col_wise=True`. Không StandardScaler; số threads là tùy chọn vận hành. |
| B1 | score=`title_levenshtein`. |
| B2 | score=`0.7*title_levenshtein + 0.2*author_jaccard + 0.1*year_exact`, giữ sentinel upstream và trọng số cố định. |
| Validation | `evaluate_models` dùng cùng frame/query/pool cho B1/B2/LR13/LGBM13; NumPy stable sort giữ thứ tự gốc. |
| `heapq` khi export | Chỉ giữ tối đa 5 candidates/query bằng tuple `(score,-original_order,ref_id)`; trạng thái query được giữ qua batch boundary. Query phải liên tiếp; stable ties được bảo toàn. |

Không post-process DOI để tăng rank. Validation/Test không dùng để đổi weights,
features hoặc chọn lại primary. Bỏ DOI không giải quyết lỗi metadata, label bias
hoặc referenced works trùng giữa Train/Valid.

## 3. Split, SHA256 và khóa trước Test

Prepare dùng publication-level split: mọi pair/query của một publication chỉ
ở một partition. Bốn holdouts giữ từ V1; không bốc lại theo điểm V2:

| Partition | Publications | Queries | Pairs |
| --- | ---: | ---: | ---: |
| Train | 18.638 | 795.423 | 23.392.306 |
| Validation | 2 | 248 | 28.208 |
| Test | 2 | 54 | 4.512 |
| Tổng | 18.642 | 795.725 | 23.425.026 |

Valid: `2604.00125` manual + `2604.03553` auto. Test: `2604.01323` manual +
`2603.18656` auto. SHA256 CSV split:
`95daea87143e14fd3d7011abf82fa9d144e4ad31c6d596741f4a4fd68905ef51`.
`.gitattributes` giữ nguyên byte CSV; không đổi newline hoặc edit file bằng Excel.

Prepare kiểm **đủ năm SHA256 trước khi tạo thư mục output**, rồi kiểm lại hash
mỗi nguồn sau khi đọc để phát hiện nguồn đổi giữa run. Kiểm size đơn thuần
không phát hiện được file bị sửa nhưng giữ nguyên kích thước.

Trainer chỉ đọc Train/Valid, tạo model files và `global5_pretest_model_lock.json`
khóa feature order, primary, split/dataset/model hashes và Validation metrics.
Test/Export gọi `guard()` kiểm khóa và hashes trước nạp joblib. Chỉ nạp model
do nhóm tạo. Field `protocol` trong model lock giữ tên lịch sử `...BEFORE_TEST_v1`;
data split protocol là V2. Không sửa strings/manifests để làm lại kết quả trông mới hơn.

**Hai giới hạn quan trọng:** 120 Train publications có `label_source=unverified`
so với map cũ; holdouts đã được xem ở V1 lịch sử. V2 không phải blind Test
hoàn toàn mới. Ngoài ra statement yêu cầu holdouts nhân với số thành viên `k`;
snapshot này có 1 manual + 1 auto mỗi holdout (`k=1`). Nhóm phải xác nhận phạm vi
nộp với thành viên/giảng viên trước công bố tuân thủ toàn nhóm; không đổi split
đã khóa trong đợt chuẩn hóa code.

## 4. Cài và chạy trên Windows PowerShell

Từ repository root:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-m3-global5.txt
# Pin môi trường kiểm thử hiện tại nếu dùng Python3.13:
# .\.venv\Scripts\python.exe -m pip install -r requirements-m3-global5-v2-tested.txt
.\M3_GLOBAL5_V2_RUN.ps1 -Phase check
.\M3_GLOBAL5_V2_RUN.ps1 -Phase all -RunId v2_repro_01 -DryRun
```

Mặc định không có `-Phase` là `check`: chỉ đọc, không tạo output, không train.
Nếu execution policy chặn script, chạy riêng tiến trình, ví dụ:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\M3_GLOBAL5_V2_RUN.ps1 -Phase check
```

Generator và phase `freeze` đã được xóa. Config/code V2 đã có trong Git;
khả năng tái lập được giữ bằng năm nguồn đúng SHA256, split/manifest đã khóa
và Prepare V2. `-Phase freeze` bị từ chối, không sinh lại code hoặc chọn lại split.

### Các phase độc lập

Các lệnh sau **thực sự thực thi**; không chạy trong đợt chuẩn hóa README này.
Dùng cùng một `RunId` mới, chưa có outputs. Không chạy đồng thời hai process
vào cùng thư mục và không dùng run mới để chọn lại model dựa trên Test.

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase prepare -RunId v2_repro_01
.\M3_GLOBAL5_V2_RUN.ps1 -Phase train   -RunId v2_repro_01 -NumThreads 4
.\M3_GLOBAL5_V2_RUN.ps1 -Phase test    -RunId v2_repro_01
.\M3_GLOBAL5_V2_RUN.ps1 -Phase export  -RunId v2_repro_01
.\M3_GLOBAL5_V2_RUN.ps1 -Phase audit   -RunId v2_repro_01
```

`all` gọi đúng năm phase này, **không gọi freeze**, và kiểm tất cả output chưa
tồn tại trước khi bắt đầu. Không tự xóa output để chạy lại; chọn RunId khác.
DryRun chỉ in kế hoạch, không thực thi hoặc chứng minh input đã hợp lệ.
Runner ưu tiên `.venv\Scripts\python.exe`; có thể truyền `-PythonExe` nếu cần.

### Gọi Python trực tiếp

```powershell
$py = '.\.venv\Scripts\python.exe'
$split = '.\configs\m3_global5_v2\global5_publication_split_v2.csv'
$manifest = '.\configs\m3_global5_v2\global5_split_manifest_v2.json'
$prep = '.\outputs\global5_prepared_v2_repro_01'
$models = '.\outputs\global5_models_v2_repro_01'

& $py -m scripts.m3_global5_v2.M3_GLOBAL5_PREPARE_V2 `
  --split $split --manifest $manifest `
  --r1 .\data\m3\global5_input_v2\range_1\dataset_pairs.parquet `
  --r2 .\data\m3\global5_input_v2\range_2\dataset_pairs.parquet `
  --r3 .\data\m3\global5_input_v2\range_3\dataset_pairs.parquet `
  --r4 .\data\m3\global5_input_v2\range_4\dataset_pairs.parquet `
  --r5 .\data\m3\global5_input_v2\range_5\dataset_pairs.parquet `
  --out-dir $prep
# Để chỉ kiểm nguồn, thêm --check-only và dừng ở Prepare, không chạy các lệnh sau.
& $py -m scripts.m3_global5_v2.M3_GLOBAL5_TRAIN_VALIDATE_V2 --prepared-dir $prep --out-dir $models --num-threads 4
& $py -m scripts.m3_global5.M3_GLOBAL5_TEST_AND_EXPORT --phase test --prepared-dir $prep --model-dir $models --split $split --manifest $manifest --out-dir .\outputs\global5_test_v2_repro_01
& $py -m scripts.m3_global5.M3_GLOBAL5_TEST_AND_EXPORT --phase export --prepared-dir $prep --model-dir $models --split $split --manifest $manifest --out-dir .\outputs\global5_predictions_v2_repro_01
& $py -m scripts.m3_global5_v2.M3_GLOBAL5_HANDOFF_AUDIT_V2 --repo . --prepared-dir $prep --model-dir $models --test-dir .\outputs\global5_test_v2_repro_01 --pred-dir .\outputs\global5_predictions_v2_repro_01 --report-dir .\outputs\global5_handoff_audit_v2_repro_01
```

Test/Export giữ namespace `scripts.m3_global5` để giữ CLI đang vận hành,
nhưng import trực tiếp FEATURES/META/evaluation/hash/guard helpers từ trainer V2.
Các helpers được kiểm AST tương đương với V1 trước khi xóa trainer cũ; không
đổi cách tính điểm, MRR hoặc parameters. Tham số dirs/split/manifest quyết định
snapshot. Handoff chỉ còn module canonical `scripts.m3_global5_v2.M3_GLOBAL5_HANDOFF_AUDIT_V2`;
wrapper root đã xóa. Các lệnh trong tài liệu này gọi implementation còn tồn tại.

Để audit lại artifacts V2 đã có, chọn **report directory mới**:

```powershell
.\M3_GLOBAL5_V2_RUN.ps1 -Phase audit -RunId v2_01 -AuditReportDir .\outputs\global5_handoff_audit_v2_review_02
```

Audit chỉ đọc/hash/scan schema/query, không fit hoặc tính lại Test MRR.

## 5. Output và kết quả đã khóa

| Thư mục local | File cần giữ |
| --- | --- |
| `global5_prepared_<RunId>` | train/valid/test pairs + `global5_prepared_manifest.json` |
| `global5_models_<RunId>` | hai joblib, Validation CSVs + `global5_pretest_model_lock.json` |
| `global5_test_<RunId>` | `global5_test_metrics.json` và query/Top-5 CSVs |
| `global5_predictions_<RunId>` | `predictions.parquet`, manifest và known-GT-outside-pool CSV |
| `global5_handoff_audit_<RunId>` | `HANDOFF_GLOBAL5_V2.json` |

Predictions có 9 cột, đúng thứ tự: `arxiv_id, partition, citation_key,
groundtruth_arxiv_id, cand_1, cand_2, cand_3, cand_4, cand_5`. IDs/keys không null;
GT/candidates cho phép null; partition là dictionary/string values train/valid/test;
candidates không trùng và padding null ở cuối khi pool dưới 5. Chỉ publications
thuộc split có rows. Không tự thêm bảng M1/M2 hoặc publish Hugging Face ở đây.

Kết quả dưới đây **đọc từ artifacts đã khóa**, không train/tính lại:

| Validation (248 queries: 146 Positive, 102 GT null) | MRR@5 toàn queries |
| --- | ---: |
| B1 | 0.582661 |
| B2 | 0.585685 |
| LR13, primary | **0.588710** |
| LightGBM13 | 0.586694 |

**Test LR13:** MRR@5 = **0.833333**, 54 queries (45 Positive, 9 GT null).
Không suy đoán Test metric của model khác từ metric LR13. Nguồn:
[model lock/Validation](../../results/m3_global5_v2/global5_pretest_model_lock.json),
[Test JSON](../../results/m3_global5_v2/global5_test_metrics.json),
[predictions manifest](../../results/m3_global5_v2/global5_predictions_manifest.json),
[handoff PASS](../../results/m3_global5_v2/HANDOFF_GLOBAL5_V2.json).
Các bản sao JSON giữ nguyên byte/hash với artifact local, không phải lần chạy mới.

**795.725 predictions**, một known-GT-outside-pool; predictions SHA256:
`3d4cec3ea72751a91d69e011e011ece4f5afa9cba74373946b018d7152910cbb`.

MRR@5 là trung bình `1/rank` nếu GT trong Top 5, ngược lại 0. GT null và GT đã
biết ngoài pool đóng góp 0 trong strict MRR đang dùng; báo cáo thêm positive-only
và counts để hiểu giới hạn. MRR không phải accuracy; model không có abstention
cho query không có match. `unknown` đã bị data owner loại khỏi pairs không
đồng nghĩa `no_match`; không đổi labels để cải thiện điểm.

Tái lập đúng input/code/protocol không bảo đảm byte joblib/Parquet identical
trên mọi phiên bản thư viện/OS. Hash lock thuộc **run cụ thể**; run mới phải
khóa artifacts mới và không ghi đè/hash-laundering artifacts cũ.

## 6. Kiểm thử, merge và bàn giao

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_m3_global5_contract.py tests/test_m3_global5_v2_contract.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -B -m scripts.m3_global5_v2.M3_GLOBAL5_PREPARE_V2 --help
```

Tests mới kiểm corruption giữ size, thiếu hash, check-only không ghi, source
không đổi, labels/feature order/partitions qua batch, stable ties/schema Top-5,
model lock trước deserialize, CLI compatibility và PowerShell dry-run/refuse
existing outputs. Chỉ dùng fixtures/Dummy model, không train full hoặc tính
lại Test thật. Kết quả thực tế của đợt chuẩn hóa nằm ở
[MERGE_READINESS](../../MERGE_READINESS.md).

[Checklist Hugging Face](../huggingface/README.md) dành cho thành viên xuất bản;
chưa có dataset public được xác nhận. [History](../history/README.md) phân biệt
Range1/V1 với V2, không dùng các kết quả cũ thay số V2. Không merge/rebase/main
trong đợt công việc này.
