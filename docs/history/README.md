# Chỉ mục lịch sử M3 — không phải pipeline hiện tại

Pipeline canonical là [Global5 V2](../m3_global5_v2/README.md). Phân loại theo
file: [FILE_CLASSIFICATION.csv](../m3_global5_v2/FILE_CLASSIFICATION.csv).

## ARCHIVE được giữ tại đường dẫn cũ

| Nhóm | Files / lý do giữ |
| --- | --- |
| Range1 | `M3_RANGE1_V2_MODEL.py`, `M3_R1_HARD_VALID_PREPARE.py`, `M3_R1_HARD_VALID_TRAIN_COMPARE.py`, `M3_R1_HARD_VALID_EVAL_RESUME.py`, `M3_R1_LR13_FEATURE_ABLATION.py`, `M3_R1_TRAIN_DIFFICULTY_AUDIT.py` |
| Audits cũ | `M3_GLOBAL5_PREDICTIONS_AUDIT_READONLY.py`, `M3_GLOBAL5_PREDICTIONS_AUDIT_READONLY_V2.py` |
| Generator snapshot V2 | `M3_GLOBAL5_V2_FREEZE_INPUTS_AND_PATCH.py`, `M3_GLOBAL5_V2_LATEST_DRIVE_SOURCE_INVENTORY.csv`; không phải bước của `all` |
| Global5 V1 | `configs/m3_global5/`, `results/m3_global5/`, `docs/m3_global5/README.md`, `scripts/m3_global5/M3_GLOBAL5_PREPARE_READONLY.py` |

Không xóa hoặc tự di chuyển các files này vì CLI, imports, manifests và mô tả
run cũ có thể tham chiếu đúng tên gốc. Giữ đường dẫn để truy vết; ARCHIVE nói về
vai trò lịch sử, không có nghĩa đã đổi byte nguồn/artifacts đã khóa.

Hai files namespace V1 vẫn **KEEP/shared** cho V2:
`scripts/m3_global5/M3_GLOBAL5_TEST_AND_EXPORT.py` và module
`M3_GLOBAL5_TRAIN_VALIDATE.py` nó import để lấy FEATURES/evaluate_models.
Không di chuyển chúng làm gãy imports/contract tests. V1 prepare còn được
generator lịch sử đọc như template; không dùng thay V2 prepare có preflight SHA.

## Hướng dẫn được lưu riêng

[Hướng dẫn V2 ban đầu](M3_GLOBAL5_V2_HUONG_DAN_HOAN_THANH_2026-11-29.md) giữ
nguyên nội dung lúc viết, gồm câu “chưa thực thi”. Nó không phản ánh trạng thái
PASS sau đó. Guide tại root hiện trỏ sang README V2 mới.

**DELETE: không có file nguồn nào bị xóa vĩnh viễn.** Chưa có bằng chứng đủ
chắc để bỏ entrypoints lịch sử/artifacts đã khóa. Không phục hồi ZIP, dataset,
model hay outputs lớn từng được dọn ở commit trước.
