# Bàn giao chính thức — Milestone 3 Reference Matching: Machine Learning & Evaluation

Đây là **một bộ kết quả đã khóa**, LR13 là mô hình chính. Không train hoặc tính
lại Test khi đổi tên. Hướng dẫn triển khai ở [README M3](../../src/m3_matching/README.md)
và [tài liệu kỹ thuật](../../docs/m3_ml/README.md).

## Bàn giao và evidence

- **Hugging Face:** nhận `predictions.parquet`, 795.725 rows, 9 cột. Parquet
  không có trong Git; chủ ML bàn giao riêng từ thư mục local này.
- **Evidence:** `model_lock.json` chứa nguyên Validation metrics; `test_metrics.json`
  chứa Test metrics bốn phương pháp. Không tạo JSON Validation trích xuất trùng.
- `prepared_manifest.json`, `predictions_manifest.json`, `handoff_audit.json`
  là các bản đổi tên nguyên byte, giữ trọn liên kết split, models và nguồn.
- Hai joblib trong `models/` cũng bàn giao riêng, không commit; CSV một known GT
  ngoài pool giữ nguyên. Không mang trung gian hàng chục triệu pairs vào bundle.
- [artifact_index.json](artifact_index.json) ghi mapping tên/đường dẫn lịch sử,
  sizes và SHA; [provenance.json](provenance.json) giữ chứng cứ lịch sử Test.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `prepared_manifest.json` | 3111 | `b13efb845f1937eefe4d9d32986ac4def73d2b8623a8f33b7772bc51ca93cba2` |
| `model_lock.json` | 2617 | `1510092b5aa994cc3c689618b3d3adfe520cfc3e450f6e32c242262173b89d32` |
| `test_metrics.json` | 1957 | `2abead791784ec465d6c580ad6f3d64d5b3a351a04730dfc1a6b23e96eb45ec8` |
| `predictions_manifest.json` | 1524 | `26c61a97e33fe7a459464027e0e3cf3bc1790d72854b63216eb6921d7582b1c2` |
| `handoff_audit.json` | 1047 | `99e1233b9641b36166649284f9840f923acc69c078a1e0aafb7457287f69086b` |
| `predictions.parquet` | 24508022 | `3d4cec3ea72751a91d69e011e011ece4f5afa9cba74373946b018d7152910cbb` |
| `known_gt_outside_pool.csv` | 112 | `f3e5e063b2707eb6d4359c54128c82a709bf7317f8c57c7aed41a1ea6756dfe9` |
| `models/lr13_model.joblib` | 1961 | `8274f0fcbfebb6430bc3183984818f747a48333c9e459a9f7dbc6356a6c94cb2` |
| `models/lgbm13_model.joblib` | 1074674 | `274af68a565c0ba533473446f41310ed10da0a462b43d6b2eb51a4f3f5e7b8ae` |

## Phạm vi và giới hạn

Validation MRR@5 B1/B2/LR13/LightGBM13 lần lượt 0.582661 / 0.585685 /
0.588710 / 0.586694. Cả bốn Test MRR@5 là 0.833333 trên 54 queries; không có
bằng chứng LR13 vượt baseline trên Test. GT-null RR=0, chưa có abstention.

Test publications đã từng được xem trong thí nghiệm trước. Nguồn nhãn của 120
Train publications còn cần xác minh; quota holdout theo `k` cần nhóm xác nhận.
Chưa tuyên bố đã publish Hugging Face. ZIP thử nghiệm nằm ngoài repository.

Paths tuyệt đối, tên file `global5_*` và protocol lịch sử bên trong JSON được
giữ nguyên để không thay checksum. Chúng mô tả run gốc, không là hướng dẫn
chạy các module cũ. Audit nhận dirs thực tế và `--source-dir` khi chuyển máy.
Checkout mới cần chủ dữ liệu cung cấp đúng năm sources đã khóa; model/Parquet
bàn giao riêng phải khớp hash trên. Không đổi hash để chấp nhận nguồn khác.
