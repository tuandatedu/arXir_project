# Bằng chứng lịch sử tối thiểu — Global5 V1

Pipeline hiện tại: [Global5 V2](../m3_global5_v2/README.md). Các scripts
Range1/V1, generator, audits trùng và hướng dẫn cũ đã được **git rm**;
không chuyển sang thư mục experiments hoặc giữ bản sao khác.

Chỉ giữ hai JSON V1, nguyên byte:

| Bằng chứng | Lý do cần giữ |
| --- | --- |
| [Model lock trước Test](../../results/m3_global5/global5_pretest_model_lock.json) | Ghi lại LR13 được chọn làm primary trước Test, 13 features và Validation lịch sử. Đây là provenance của quyết định, không phải model lock V2. |
| [Test metrics V1](../../results/m3_global5/global5_test_metrics.json) | Xác nhận hai Test publications `2604.01323` và `2603.18656` đã được đánh giá trước V2; không thể gọi Test V2 là blind Test mới. |

Test contract chỉ đọc hai JSON này để kiểm provenance và holdout identities,
không tính lại Test MRR. Chúng không tham gia Prepare, Train hoặc inference V2.
Không giữ V1 prepared/predictions manifests, split CSV hoặc query-level CSVs:
không cần tái lập V1 để chạy V2; các liên kết hash cũ trong JSON là thông tin
lịch sử, không phải paths bắt buộc của pipeline hiện tại.

Toàn bộ source/bằng chứng trước cleanup vẫn xem được ở commit
[`b19d58c`](https://github.com/tuandatedu/arXir_project/tree/b19d58cba94c649579a7a4875b4d3956647b5faa).
Ví dụ chỉ đọc: `git show b19d58c:<path-cũ>`.
[MERGE_READINESS](../../MERGE_READINESS.md) và
[FILE_CLASSIFICATION.csv](../m3_global5_v2/FILE_CLASSIFICATION.csv) ghi đủ các
files đã xóa, thay thế và lý do. Không dùng số liệu V1 thay cho kết quả V2.
