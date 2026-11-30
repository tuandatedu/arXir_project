# M3-model — kiểm tra trước merge sau cleanup

Ngày: **30/11/2026**. Cleanup tiếp nối commit chuẩn hóa
`b19d58cba94c649579a7a4875b4d3956647b5faa`, không làm lại thí nghiệm.
Đã **git rm 23 files**; không chuyển sang experiments hay giữ bản sao source
cũ trong repo. Tạo commit cleanup riêng trên `M3-model`, không merge, rebase,
force-push hoặc thay đổi main. Commit cleanup chỉ được tạo local trong nhiệm vụ này.

## 1. Kết quả phân loại

[FILE_CLASSIFICATION.csv](docs/m3_global5_v2/FILE_CLASSIFICATION.csv) ghi đủ
139 đường dẫn trước cleanup, trạng thái hiện diện và lý do theo năm tiêu chí:
dependency V2, tests/vận hành, implementation thay thế, tái lập V2 và bằng chứng.

| Quyết định | Số files | Kết quả |
| --- | ---: | --- |
| KEEP | 114 | Code, tests, dependencies, README và bằng chứng V2; toàn bộ phần upstream của thành viên khác. |
| ARCHIVE | 2 | Chỉ hai JSON provenance V1, giữ nguyên byte tại `results/m3_global5/`; không còn script lịch sử ở root. |
| DELETE | 23 | Đã xóa thực sự bằng git rm; `present=false` trong CSV. |
| Di chuyển | 0 | Không tạo thư mục chứa lại source đã xóa. |

Còn **116 files tracked**. Không tính `data/`, `outputs/`, `.venv/` local-only.
Git history tại commit trước cleanup vẫn giữ đầy đủ thí nghiệm cũ.

## 2. Danh sách đã xóa và lý do

| Files đã git rm | Căn cứ xóa / thay thế |
| --- | --- |
| `M3_RANGE1_V2_MODEL.py` | Thí nghiệm Range1; không có import/caller trong pipeline V2 hoặc tests hiện hành. |
| `M3_R1_HARD_VALID_PREPARE.py` | Prepare thí nghiệm cũ, thay bằng Prepare Global5 V2. |
| `M3_R1_HARD_VALID_TRAIN_COMPARE.py` | Trainer Range1, thay bằng Train/Validate V2. |
| `M3_R1_HARD_VALID_EVAL_RESUME.py` | Chỉ gọi trainer Range1 đã bỏ, không phục vụ evaluation cuối. |
| `M3_R1_TRAIN_DIFFICULTY_AUDIT.py` | Audit phát triển, không là đầu vào runtime V2. |
| `M3_R1_LR13_FEATURE_ABLATION.py` | Feature ablation đã kết thúc; V2 dùng cố định 13 features, không chạy chọn lại. |
| `M3_GLOBAL5_PREDICTIONS_AUDIT_READONLY.py` | Chức năng kiểm predictions đã có handoff canonical V2. |
| `M3_GLOBAL5_PREDICTIONS_AUDIT_READONLY_V2.py` | Audit cũ trùng chức năng, không còn caller vận hành. |
| `M3_GLOBAL5_V2_FREEZE_INPUTS_AND_PATCH.py` | Generator khởi tạo một lần; V2 đã có code/split/manifest trong Git. Phase freeze đã bỏ. |
| `M3_GLOBAL5_V2_HANDOFF_AUDIT.py` | Wrapper không cần duy trì; runner/tests/docs gọi canonical module trực tiếp. |
| `scripts/m3_global5/M3_GLOBAL5_PREPARE_READONLY.py` | Template Prepare V1 chỉ cần cho generator đã xóa; V2 Prepare đầy đủ preflight SHA. |
| `scripts/m3_global5/M3_GLOBAL5_TRAIN_VALIDATE.py` | Dependency Test/Export đã thay bằng trainer V2 và kiểm thử thành công trước khi xóa. |
| `M3_GLOBAL5_V2_HUONG_DAN_HOAN_THANH.md` | Redirect guide dư, đã có README root và README V2 đầy đủ. |
| `M3_GLOBAL5_V2_LATEST_DRIVE_SOURCE_INVENTORY.csv` | Năm nguồn, sizes và SHA đã có trong manifest V2; các thống kê so sánh/unknown lịch sử còn truy xuất được từ Git, không là đầu vào tái lập V2. |
| `docs/history/M3_GLOBAL5_V2_HUONG_DAN_HOAN_THANH_2026-11-29.md` | Guide khởi tạo cũ trùng nội dung, có lệnh freeze hết hiệu lực; lấy từ Git khi cần. |
| `docs/m3_global5/README.md` | Hướng dẫn chạy V1 không thuộc pipeline cuối; lịch sử tối thiểu chuyển nội dung giải thích sang history README hiện có. |
| `configs/m3_global5/global5_publication_split.csv` | Split V1 không dùng cho V2; holdouts và provenance đã khóa trong manifest V2. |
| `configs/m3_global5/global5_split_manifest.json` | Manifest V1 chỉ cần khi tái lập V1, không tham gia kiểm/tái lập V2. |
| `results/m3_global5/global5_prepared_manifest.json` | Prepared evidence V1 không cần ở pipeline cuối; V2 có evidence riêng. |
| `results/m3_global5/global5_predictions_manifest.json` | Predictions V1 không dùng để nộp/tái lập V2. |
| `results/m3_global5/global5_test_query_metrics.csv` | Chi tiết query V1 không cần để chứng minh lịch sử Test; Test JSON đủ. |
| `results/m3_global5/known_gt_outside_pool.csv` | Ngoại lệ V1 không tham gia export V2; bản V2 trong outputs giữ nguyên. |
| `results/m3_global5/validation_query_metrics.csv` | Chi tiết Validation V1 không cần; model lock giữ thông tin quyết định tối thiểu. |

Không mất bằng chứng bắt buộc của kết quả cuối: configs V2, năm JSON evidence
V2 và toàn bộ local models/predictions/manifests đã PASS đều giữ nguyên.

## 3. Files giữ lại và dependency kỹ thuật

| File / nhóm còn giữ | Lý do kỹ thuật |
| --- | --- |
| `M3_GLOBAL5_V2_RUN.ps1` | Runner duy nhất với check, prepare, train, test, export, audit, all; default check chỉ đọc. Không còn phase freeze. |
| `scripts/m3_global5_v2/M3_GLOBAL5_PREPARE_V2.py` | Đọc năm full pair datasets theo batch; kiểm đủ SHA trước output và dùng split đã khóa. Không sửa implementation trong cleanup. |
| `scripts/m3_global5_v2/M3_GLOBAL5_TRAIN_VALIDATE_V2.py` | Huấn luyện LR13/LightGBM13, Validation B1/B2, tạo pre-Test lock; cung cấp evaluation/hash helpers cho Test/Export. Giữ nguyên bytes, parameters và feature order. |
| `scripts/m3_global5/M3_GLOBAL5_TEST_AND_EXPORT.py` | Implementation Test/Export duy nhất, CLI đang dùng trong runner/docs. Giữ namespace để tránh đổi lệnh; không còn import trainer V1. |
| `scripts/m3_global5/__init__.py` | Package marker cho CLI Test/Export; không phải dependency vào V1. |
| `scripts/m3_global5_v2/M3_GLOBAL5_HANDOFF_AUDIT_V2.py` | Implementation handoff canonical duy nhất; xác minh artifact hash/schema/query, không fit hoặc tính MRR. Giữ nguyên bytes. |
| `configs/m3_global5_v2/`, `results/m3_global5_v2/` | Split/manifest và bằng chứng đã khóa; tái lập/kiểm chứng phải dùng đúng snapshot. |
| Hai JSON V1 + `docs/history/README.md` | Model lock chứng minh quyết định LR13 trước Test; Test metrics chứng minh hai Test publications đã được đánh giá trong V1. Xem [giải thích lịch sử](docs/history/README.md). |
| Tests, README root/V2, HF checklist/template và requirements | Cần vận hành/kiểm chứng/bàn giao; cập nhật links và lệnh sau cleanup. |
| Toàn bộ `src/`, M1 notebooks và tài liệu thành viên | Ngoài phạm vi cleanup ML, không sửa hoặc xóa. |

Trước khi xóa trainer V1, đã đối chiếu AST của **FEATURES, META, METHODS,
PRIMARY, sha, require, evaluate_models** với trainer V2: giống nhau hoàn toàn.
Chuyển import và chạy 58 tests PASS trước git rm; sau git rm chạy lại PASS.
Toàn bộ function bodies Test/Export không đổi; chỉ phần import trỏ sang V2.
CLI Python module và direct script đều được kiểm `--help`.

Không còn dependency runtime cần giữ vào trainer/Prepare/configs V1. Namespace
`scripts.m3_global5` còn cần cho CLI Test/Export; không được xóa cả directory.
Hai JSON V1 chỉ phục vụ tài liệu/test provenance, không tham gia inference.
Field protocol `...BEFORE_TEST_v1` trong model lock V2 là định danh lịch sử đã
khóa, không phải import file V1; không sửa string để làm mới artifact.

## 4. Pipeline và khả năng tái lập

Prepare V2 → Train LR13/LightGBM13 + Validation B1/B2 → Test sau model lock →
Export Top-5 → Audit. Các lệnh hiện hành ở
[README root](README.md) và [README V2](docs/m3_global5_v2/README.md).
Generator chỉ sinh code/split lần đầu, không cần để tái lập snapshot đã có.
Giữ năm nguồn đúng SHA, CSV/manifest V2 và chạy Prepare với RunId mới;
không đổi hash, labels, candidates hoặc split để chấp nhận nguồn khác.

SHA256 split CSV giữ nguyên:
`95daea87143e14fd3d7011abf82fa9d144e4ad31c6d596741f4a4fd68905ef51`.
Predictions giữ nguyên 795.725 rows, SHA256:
`3d4cec3ea72751a91d69e011e011ece4f5afa9cba74373946b018d7152910cbb`.
Train vẫn 23.392.306 pairs. Validation MRR@5 B1/B2/LR13/LightGBM13 vẫn
0.582661 / 0.585685 / 0.588710 / 0.586694; Test LR13 vẫn 0.833333 trên 54 queries.
Số liệu đọc từ [evidence V2](results/m3_global5_v2/), không chạy lại.

## 5. Kiểm tra sau khi xóa

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_m3_matching.py tests/test_m3_doi.py tests/test_m3_global5_contract.py tests/test_m3_global5_v2_contract.py -q -p no:cacheprovider
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\M3_GLOBAL5_V2_RUN.ps1 -Phase check
git diff --check
git diff --cached --check
```

| Kiểm tra | Kết quả |
| --- | --- |
| Sau đổi imports, trước xóa V1 | PASS: 58 passed in 4.80s. |
| Sau git rm | PASS: 58 passed in 4.94s; không skip hoặc fail. |
| Regression coverage | Metrics/null-GT/known-GT-outside-pool, stable ties, feature order, synthetic batching/export/schema/null padding, model lock trước deserialize, CLI và runner không ghi đè. |
| Freeze đã bỏ | PASS: contract test xác nhận `-Phase freeze` bị từ chối, không chạy Python hoặc tạo output. |
| Helpers / Test-Export | PASS: AST helpers tương đương trước chuyển import; function bodies Test/Export và trainer V2 không đổi. |
| Integrity | PASS: 100 files bảo vệ gồm toàn bộ source thành viên, configs/evidence V2, raw inputs và frozen outputs/model/predictions giữ nguyên SHA. Hai JSON V1 giữ nguyên riêng. |
| Python syntax / project imports | PASS: AST parse 74 files Python; 169 absolute imports nội bộ trỏ tới module/package còn tồn tại. |
| PowerShell syntax / CLI | PASS: ParseFile không có parse errors; năm CLI help qua tests, thêm direct Test/Export --help từ ngoài repo cũng PASS. |
| Markdown / runtime references | PASS: 38 links local hợp lệ; không còn tham chiếu script đã xóa trong scripts/tests. Tên file trong bảng xóa và CSV là bản ghi cleanup, không phải lệnh chạy. |
| SHA check-only trên nguồn thật | PASS: đủ năm SHA và split khớp manifest; không tạo output. |
| `git diff --check` / `git diff --cached --check` | PASS; kiểm lại staged diff trước commit. |

Không huấn luyện full, không chạy phase Test hoặc tính lại Test MRR. Không ghi
đè bất kỳ outputs/model/predictions/manifests. Không stage dữ liệu lớn hoặc
`data/`, `outputs/`, `.joblib`, `.parquet`.
Evidence cleanup local: `C:\1_HDD\IntroDS_M3\cleanup_m3_model_20261130\`.

## 6. Giới hạn và phối hợp trước merge/nộp bài

[Statement M3](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/)
được giải thích trong README: pointwise binary classification → Top-5,
13 features loại DOI, batching/memmap/scaler, B1/B2, publication split,
pre-Test lock và MRR với null-GT RR=0. Không nhận phần Cleaning/Labeling/Features
của thành viên khác là code ML.

- Chủ M3 dữ liệu cần xác minh provenance của 120 Train publications; bỏ DOI
  feature không chứng minh đã hết bias do automatic GT.
- Test publications từng được xem trong V1; không phải blind Test mới. Không
  dùng cleanup hoặc kết quả Test để chọn lại model/features/weights.
- Nhóm xác nhận quota theo số thành viên `k`: snapshot giữ 1 manual + 1 auto ở
  mỗi Valid/Test, tương ứng k=1. Không tự đổi split đã khóa trong nhiệm vụ này.
- Chủ Hugging Face tích hợp năm bảng M1/M2 với predictions, điền
  [checklist/template sáu configs](docs/huggingface/README.md), kiểm schema,
  sharding/hash/license, viewer và URL public. Chưa publish; venv không có
  PyYAML, template mới được kiểm cấu trúc sáu configs, chưa kiểm Hub viewer.
- `src/m3_matching/run_m3.py` và exporter HF tổng thể còn stub của upstream;
  pipeline ML độc lập không phụ thuộc chúng. Không sửa phần này trong cleanup.

Đối chiếu read-only với `origin/main` tại
`9ec8f7860578d9b9799add02141552b9ec2fb238` (ref từ lần fetch trước) cho thấy
`README.md` là đường dẫn thay đổi chồng nhau. Không chạy merge thử. Khi review,
giữ hướng dẫn/notebooks/Rev14 M1/M2 của main và nối workflow ML V2. Nếu main
tiến thêm, cần kiểm lại; không bảo đảm không có conflict về ngữ nghĩa.

Sau kiểm tra, tạo commit cleanup riêng trên M3-model. Chưa push commit cleanup,
chưa merge, chưa rebase, không thay đổi main.
