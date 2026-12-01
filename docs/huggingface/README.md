# Bàn giao Hugging Face — checklist cho thành viên xuất bản

Theo [statement M3](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/),
dataset public cuối cùng dùng sáu bảng Parquet phẳng và dataset card ở root.
Phần ML **chỉ bàn giao predictions và evidence**, không thay năm bảng M1/M2,
không thực hiện upload và chưa xác nhận dataset public/URL nộp bài.

## Dataset card

Sao chép [README_TEMPLATE.md](README_TEMPLATE.md) thành `README.md` ở
**dataset repository Hugging Face**, không phải README source GitHub. YAML đầu
file có đủ configs `papers`, `references`, `elements`, `hierarchy`, `bibtex`,
`predictions`; đặt đúng các shard ở `data/<table>/*.parquet` và điền nội dung
còn thiếu. Không cần custom loading script.

`split: train` trong YAML là tên split để Hub đọc một bảng, **không phải** gán
lại partition ML. `predictions.partition` vẫn giữ train/valid/test của M3.
Không lọc Test ra khỏi predictions hoặc đổi GT để phù hợp YAML.

```text
<dataset-repo>/
  README.md
  data/papers/*.parquet
  data/references/*.parquet
  data/elements/*.parquet
  data/hierarchy/*.parquet
  data/bibtex/*.parquet
  data/predictions/*.parquet
```

## Checklist phối hợp

- [ ] Chủ M1 cung cấp `papers`, `references`, version/hash và schema;
      references chỉ chứa arXiv-keyed rows.
- [ ] Chủ M2 cung cấp `elements`, `hierarchy`, `bibtex`, version/hash và schema
      deduplicate nhiều versions; xác nhận `arxiv_id` nhất quán với M1/M3.
- [ ] Chủ ML bàn giao predictions chính thức, SHA256
      `3d4cec3ea72751a91d69e011e011ece4f5afa9cba74373946b018d7152910cbb`,
      795.725 rows, cùng prepared/model/predictions manifests và handoff PASS.
- [ ] Kiểm 9 cột: `arxiv_id,partition,citation_key,groundtruth_arxiv_id,cand_1..cand_5`;
      unique query, candidates đúng publication/pool, không trùng, null padding.
- [ ] Tất cả schema phẳng, chỉ primitive hoặc `list[string]` một cấp;
      không nhét `external_ids` object/JSON blob vào official tables.
- [ ] Chốt provenance 120 Train publications unverified, hạn chế holdouts từng
      được xem trong thí nghiệm lịch sử và phạm vi số thành viên `k` cho split.
- [ ] Chia shards mà không đổi dữ liệu; lưu hash từng shard và manifest
      liên kết file predictions gốc. Hash shard có thể khác hash file gốc.
- [ ] Điền tác giả, nguồn, version và license đã xác nhận; không tự chọn license.
- [ ] Kiểm YAML/config names, paths và row counts; thử dataset viewer và
      streaming sau upload. Template chưa chứng minh viewer PASS.
- [ ] Xác nhận dataset repo public và URL chính thức; nhóm nộp URL qua Moodle.

`src/m3_matching/export_hf.py` vẫn là stub. Không dùng exporter giả hoặc nói đã
publish đủ 6 bảng. Việc hoàn thiện/upload thuộc thành viên Hugging Face;
[MERGE_READINESS](../../MERGE_READINESS.md) ghi phần cần phối hợp.

Bộ nhận từ phần ML: [submission/m3_ml](../../submission/m3_ml/README.md).
Chỉ `predictions.parquet` là bảng cần tích hợp; JSON, models và provenance là
bằng chứng kỹ thuật, không thêm thành configs dữ liệu. Không upload ZIP nghiên cứu.
