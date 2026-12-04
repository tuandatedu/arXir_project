---
configs:
  - config_name: papers
    data_files:
      - split: train
        path: data/papers/*.parquet
  - config_name: references
    data_files:
      - split: train
        path: data/references/*.parquet
  - config_name: elements
    data_files:
      - split: train
        path: data/elements/*.parquet
  - config_name: hierarchy
    data_files:
      - split: train
        path: data/hierarchy/*.parquet
  - config_name: bibtex
    data_files:
      - split: train
        path: data/bibtex/*.parquet
  - config_name: predictions
    data_files:
      - split: train
        path: data/predictions/*.parquet
---

# arXiv Project — dataset card template, chưa publish

**Người xuất bản phải điền và kiểm chứng nội dung này trước upload.**
Đây là template, không phải tuyên bố dataset đã được nộp/public.

## Dataset và nguồn

- Nhóm/tác giả: **cần điền**.
- Dataset version và ngày snapshot: **cần điền**.
- Source repository/commit: **cần điền commit immutable sau review**.
- URL public và license được nhóm xác nhận: **cần điền**.
- Assigned ranges, nguồn arXiv/Semantic Scholar, giới hạn crawl: **chủ M1 điền**.
- Quy trình parsing/dedup nhiều versions: **chủ M2 điền**.

## Bảng và schema

| Config | Nội dung | Chủ bàn giao |
| --- | --- | --- |
| papers | Metadata publication | M1 |
| references | Reference có arXiv ID, cùng citing publication | M1 |
| elements | Elements hợp nhất/deduplicate qua versions | M2 |
| hierarchy | Cạnh parent–node theo version | M2 |
| bibtex | BibTeX chuẩn hóa/deduplicate | M2 |
| predictions | Một row/query đã dùng cho matching; Top-5 arXiv IDs | M3 ML |

**Chủ năm bảng đầu bổ sung schema và row counts, không suy từ M3.**
Tất cả cột phẳng; chỉ cho phép list string một cấp cho trường cần thiết.

Predictions chính thức: 795.725 rows, 9 cột gồm `arxiv_id` string non-null,
`partition` dictionary/string non-null, `citation_key` string non-null,
`groundtruth_arxiv_id` string nullable, `cand_1` đến `cand_5` string nullable.
Giữ `partition` train/valid/test trong dữ liệu; YAML loader split `train` không
thay partition thí nghiệm. Ghi hash/shard manifest của bản upload thực tế.

## Labels, split và evaluation

Labeling/14 features do chủ dữ liệu M3 mô tả, kèm link tài liệu và provenance.
Models dùng 13 features, loại `doi_match`; primary LR13 chốt trước Test,
LightGBM13/B1/B2 là đối chứng. Split theo publication, giữ holdouts từ thí nghiệm lịch sử.
Điền Test LR13 `mrr_at_5` và số `matching_queries` từ báo cáo đã xác minh của
run đang xuất bản. Mẫu số chỉ gồm query có một match trong candidate pool.

## Giới hạn

- 120 Train publications chưa xác minh nguồn nhãn so với map cũ.
- Test publications đã từng được xem trong thí nghiệm lịch sử; không phải blind Test hoàn toàn mới.
- Automatic GT có thể dựa DOI/title/author/year. Mô hình xếp hạng ứng viên
  và công trình đúng có thể nằm ngoài candidate pool.
- Cần xác nhận quota theo số thành viên `k` và schema/row counts của cả 6 bảng.

## Kiểm tra và cách tải

Người xuất bản bổ sung ví dụ tải/streaming đã thử trên URL thật, phiên bản
`datasets`, kết quả viewer và row counts từng config. Không cần custom loading
script; không ghi PASS trước khi đã kiểm tra sau upload.
