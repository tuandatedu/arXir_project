# Kiểm chứng bản nộp — M3 Reference Matching: Machine Learning & Evaluation

Ngày: **01/12/2026**. Nhánh `M3-model`, HEAD trước chỉnh sửa:
`cf20903488e92607f4eb248a96f0749b8960d0ed`. Đây là archive + đổi tên/path refactor; không train mới,
không đánh giá lại Test. Không commit/push/merge/rebase/reset hoặc đổi nhánh.
Thao tác xóa `src/m3_matching/README.pdf` đã có trước nhiệm vụ được giữ nguyên.

## Bản nộp duy nhất

```text
run_m3_ml.ps1
requirements-m3-ml.txt
requirements-m3-ml-tested.txt
src/m3_matching/ml/{__init__,prepare,train_validate,evaluate_export,audit}.py
configs/m3_ml/{publication_split.csv,split_manifest.json}
docs/m3_ml/{README.md,FILE_CLASSIFICATION.csv}
tests/{test_m3_ml_metrics,test_m3_ml_contract}.py
submission/m3_ml/
    README.md
    prepared_manifest.json
    model_lock.json              # nguyên JSON, gồm Validation metrics
    test_metrics.json
    predictions_manifest.json
    handoff_audit.json
    artifact_index.json
    provenance.json
    known_gt_outside_pool.csv
    predictions.parquet          # local-only, bàn giao riêng
    models/*.joblib              # local-only, bàn giao riêng
```

[README root](README.md) chỉ có một link README chính cho M3;
[README chung M3](src/m3_matching/README.md) giữ nội dung Người 1 đúng thứ tự
trước phần Người 2; [hướng dẫn ML](docs/m3_ml/README.md) là tài liệu kỹ thuật
bổ sung. [Bundle](submission/m3_ml/README.md) là một bộ kết quả chính thức.
Không giữ wrappers hoặc implementation trùng ở namespace scripts cũ.

## Đổi tên nguyên dữ liệu, cập nhật đường dẫn

| Trước | Sau |
| --- | --- |
| `scripts/m3_global5_v2/M3_GLOBAL5_PREPARE_V2.py` | `src/m3_matching/ml/prepare.py` |
| `scripts/m3_global5_v2/M3_GLOBAL5_TRAIN_VALIDATE_V2.py` | `src/m3_matching/ml/train_validate.py` |
| `scripts/m3_global5/M3_GLOBAL5_TEST_AND_EXPORT.py` | `src/m3_matching/ml/evaluate_export.py` |
| `scripts/m3_global5_v2/M3_GLOBAL5_HANDOFF_AUDIT_V2.py` | `src/m3_matching/ml/audit.py` |
| `M3_GLOBAL5_V2_RUN.ps1` | `run_m3_ml.ps1` |
| `requirements-m3-global5.txt` | `requirements-m3-ml.txt` |
| `requirements-m3-global5-v2-tested.txt` | `requirements-m3-ml-tested.txt` |
| `configs/m3_global5_v2/global5_publication_split_v2.csv` | `configs/m3_ml/publication_split.csv` |
| `configs/m3_global5_v2/global5_split_manifest_v2.json` | `configs/m3_ml/split_manifest.json` |
| `results/m3_global5_v2/global5_prepared_manifest.json` | `submission/m3_ml/prepared_manifest.json` |
| `results/m3_global5_v2/global5_pretest_model_lock.json` | `submission/m3_ml/model_lock.json` |
| `results/m3_global5_v2/global5_test_metrics.json` | `submission/m3_ml/test_metrics.json` |
| `results/m3_global5_v2/global5_predictions_manifest.json` | `submission/m3_ml/predictions_manifest.json` |
| `results/m3_global5_v2/HANDOFF_GLOBAL5_V2.json` | `submission/m3_ml/handoff_audit.json` |
| `docs/m3_global5_v2/README.md` | `docs/m3_ml/README.md` |
| `docs/m3_global5_v2/FILE_CLASSIFICATION.csv` | `docs/m3_ml/FILE_CLASSIFICATION.csv` |
| `tests/test_m3_global5_contract.py` | `tests/test_m3_ml_metrics.py` |
| `tests/test_m3_global5_v2_contract.py` | `tests/test_m3_ml_contract.py` |

Config/JSON và hai requirements được rename nguyên byte. Source Python dùng
lại functions hiện có, cập nhật imports/help/paths; audit thêm `--split`,
`--manifest`, `--source-dir` để chuyển máy mà không sửa manifest. Features,
parameters, label/GT, split, MRR và model selection không đổi. Những filenames
và protocol lịch sử trong JSON vẫn giữ nguyên, là provenance kỹ thuật.

## Archive ngoài repository, đã kiểm giải nén CRC + SHA

Thư mục: `C:\1_HDD\IntroDS_M3\_M3_EXPERIMENT_ARCHIVE\`.
Mỗi ZIP có `.manifest.json` ghi nguồn local/Git/ZIP cũ, path, bytes, SHA256;
đã đọc giải nén từng member để kiểm CRC và SHA, không chỉ kiểm container.

| ZIP | Files | Bytes | SHA-256 |
| --- | ---: | ---: | --- |
| `M3_Range1_Experiments.zip` | 165 | 55657746 | `f061d10f6058d4dd877269f39a47d303fded91dfd609239cdb3675ace622c7dc` |
| `M3_Previous_Global_Runs.zip` | 93 | 241734944 | `eedb97d4b8cd13f0715538213393dac9eef918ab523064e11fcfaa8cbc32b8a8` |
| `M3_Old_Reports_And_Evidence.zip` | 82 | 262426 | `b386b1b97fc48875cae789eddd4967b8916f69ead4f9ce9516d321efd58db6ff` |

Đã khôi phục source từng bị xóa từ Git và evidence từ ZIP backup có sẵn.
Không đưa final outputs, năm nguồn hiện tại, M1/M2/data-owner sources hoặc
credential files vào các ZIP cũ. Một false positive ở citation key chữ thường
đã được phân biệt với AWS key prefix phân biệt hoa/thường; không sửa CSV nguồn.

Sau backup đã xác minh, xóa **17 thư mục output cũ,51 files,317.938.726 bytes**
trong `outputs/`, gồm Range1/development/checkpoints và global runs trước đó.
Danh sách cụ thể cùng hash nằm trong `ARCHIVED_OLD_OUTPUTS.json` ngoài repo.
Đã bỏ hai JSON lịch sử, history README và package markers thừa khỏi cây source;
chúng có bản ZIP kiểm chứng trước khi xóa. Không xóa Git history.

`outputs/global5_test_01` không còn local: phục hồi được JSON/CSV từ Git/backup,
không cam kết phục hồi untracked files chưa từng được lưu. Ba thư mục
`pytest_temp_*` bị hạn chế quyền, không thuộc backup production; nội dung chưa
đọc được được ghi rõ trong archive summary, không tạo ZIP rỗng giả.

## Kiểm chứng đã thực thi

- Baseline trước đổi: **58 passed**. Sau đổi tên giữ58 tests PASS; thêm hai
  portable-audit regression cases, **60 passed**. Fixtures/Dummy models, không fit full.
- Bốn module `--help` và direct-file Test/Export `--help`: PASS trong contracts.
- Runner mới: `check` với input dir thực tế và `all -DryRun`: PASS; không ghi đè.
- Audit run gốc qua module mới: PASS trên795.725 predictions; không Test scoring.
- Năm source Parquets, split/manifest, models/predictions và frozen JSON giữ
  nguyên SHA. Bản bundle khớp byte với nguồn. Original final outputs vẫn tại
  vị trí gốc, không di chuyển sau khi tạo bundle.
- Provenance test vẫn đọc được hai JSON lịch sử từ immutable Git objects,
  kiểm SHA đã ghi, model selection và hai Test pubs; không bỏ mất test khi archive.
- Syntax, links, orphan imports và `git diff --check` được kiểm trong lần
  xác minh cuối. `FINAL_VERIFICATION.json` ngoài repo ghi kết quả chi tiết.

## Kết quả V2 lưu trữ và giới hạn

23.392.306 training pairs,795.725 predictions. Validation B1/B2/LR13/LightGBM13:
0.582661 / 0.585685 / 0.588710 / 0.586694. Test bốn phương pháp cùng0.833333
trên54 queries theo quy ước lịch sử của V2. Run mới dùng MRR@5 chính thức
với mẫu số chỉ gồm query có match trong candidate pool.
Test đã được xem trong lịch sử;120 Train pubs chưa xác minh provenance;
quota holdout theo `k` cần nhóm xác nhận. Mô hình chưa có abstention;
bỏ DOI feature không chứng minh hết bias automatic GT. Chưa publish HF.

## Chuyển máy, nhận dữ liệu và khôi phục

Fresh full checkout: cài requirements, nhận năm full pair sources đúng SHA
trong manifest, đặt vào `data/m3/inputs/range_{1..5}` hoặc dùng `-InputDir`.
Chạy `run_m3_ml.ps1 -Phase check`, rồi xem `-Phase all -DryRun` trước khi tái lập.
Không có dữ liệu/model lớn trong Git; bundle Parquet/joblib do chủ ML bàn giao
riêng. Bản nộp không phụ thuộc external ZIP để import hoặc chạy pipeline.

Git-backed provenance test cần lịch sử đầy đủ. Nếu chỉ có source ZIP/shallow
checkout, lấy hai evidence entries từ archive theo manifest hoặc bổ sung Git
objects đã chỉ định; không cần mạng trong test và không được tự thay SHA.
Raw historical paths trong immutable JSON không portable, nhưng audit nhận
paths dirs và `--source-dir`; không sửa frozen manifest để đổi máy.

Khôi phục nghiên cứu: dùng `RESTORE_ARCHIVES.md` và `restore_archive.py` trong
thư mục archive, giải nén vào thư mục **mới ngoài repo**, kiểm từng SHA. Không
chép source cũ đè package đang nộp. Artifacts gốc vẫn ở máy này để kiểm lại.

HF owner nhận duy nhất bảng predictions và five upstream tables; JSON/models/
ZIP là evidence, không tạo thêm configs. [Checklist HF](docs/huggingface/README.md)
giữ sáu YAML configs, chưa xác nhận viewer/public URL/license/quota toàn nhóm.
Các stub tích hợp upstream giữ nguyên và không dùng làm entrypoint ML.

## Kết quả kiểm chứng cuối

**60 passed in 4.39s**, Python AST73 files,170 imports nội bộ hợp lệ,
54 Markdown links hợp lệ, PowerShell AST PASS và direct CLI help từ ngoài
repository PASS. Không orphan imports. `git diff --check` PASS; index vẫn rỗng.
22 files gốc cuối không đổi SHA,9 artifacts trong bundle nguyên byte.
Config/evidence/requirements rename nguyên byte; functions Prepare/Train/
Evaluate giữ nguyên AST (chỉ đổi text log của trainer), audit thêm path options.
README Người 1 giữ232 dòng gốc đúng thứ tự trước phần ML.

Đã thực giải nén cả ba ZIP ra đĩa và kiểm lần lượt 165/93/82 files (340 tổng);
sau đó chỉ xóa bản giải nén kiểm tra tạm. ZIPs, manifests và restore helper
được giữ. Raw nguồn range_1 vẫn là input cần thiết, không lẫn với thử nghiệm cũ.
