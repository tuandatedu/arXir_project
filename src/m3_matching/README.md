# Milestone 3 — Reference Matching Pipeline

**Người làm M3 đọc file này trước khi mở code.**

Đề đầy đủ: <https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching>

Phụ thuộc: M1 có bảng `references` (ref **có arXiv ID**), M2 có bảng `bibtex` (+ hierarchy nếu dùng feature ngữ cảnh).

> **Phân công:** Người 1 phụ trách Cleaning, Labeling, Feature Engineering,
> tạo candidate pairs và chia dữ liệu. Người 2 phụ trách Modeling, Evaluation,
> Top-5 Ranking và Predictions; xem mục **Machine Learning & Evaluation (Người 2)** bên dưới.

## Bạn đang làm gì?

Với **cùng một paper**, ghép mỗi entry BibTeX (M2) với crawled reference (M1).

- Trong 1 paper: `m` bib entries × `n` refs có arXiv ID = ma trận 0/1.
- Mỗi entry labeled: **tối đa 1** ô “yes”; không khớp ref nào → hàng toàn 0.
- Model trả **top 5** `ref_arxiv_id`. Metric: **MRR@5**.
- Cuối cùng xuất **6 bảng Parquet** lên Hugging Face (papers, references, elements, hierarchy, bibtex, predictions).

> **Ghi chú về hướng dẫn cũ:** Lệnh `src.m3_matching.run_m3` bên dưới còn là
> khung CLI với `NotImplementedError`, không phải entrypoint tái lập M3 Machine Learning & Evaluation.
> Các mục thiết kế `model.py`, `evaluate.py`, `pipeline.py` và `export_hf.py`
> được giữ để mô tả khung M3; implementation ML hiện hành và trạng thái xuất
> bản được trình bày riêng trong mục Người 2. Runner thực tế là
> [run_m3_ml.ps1](../../run_m3_ml.ps1).

Chạy:

```bash
python -m src.m3_matching.run_m3
```

## Phần việc tasks 1–6 (Người 1) — đã hoàn thiện

| Task | File | Command / output |
| --- | --- | --- |
| 1. Clean data | `cleaning.py` | Normalize BibTeX and references |
| 2. Manual labels | `manual_tool.py` | Export CSV, enter confirmed ground truth, import |
| 3. Automatic labels | `labelling.py` | `auto_label_publication`, `validate_label_quota` |
| 4. Pair features | `features.py` | `pair_feature_vector`, `feature_names` |
| 5. Training pairs | `dataset.py` | `python -m src.m3_matching.prepare_dataset --demo` |
| 6. Train/valid/test split | `split.py` | `split_publications(labels, k=...)` |

Deliver to Person 2: `data/tables/{train,valid,test,dataset}_pairs.parquet`, cùng
`unknown.parquet` (entry chưa xác định), `auto_abstentions.parquet` (entry `auto_no_match` để audit),
`dataset_report.json`, `schema.json` và `manifest.json` (hash input/label/output + code commit).
Pairs được sinh & ghi **theo từng publication** (streaming Parquet);
`elements.jsonl` stream từ ZIP nên RAM thấp khi corpus lớn.

```bash
python -m src.m3_matching.manual_tool --find-candidates
python -m src.m3_matching.manual_tool --export-template <arxiv_id>
python -m src.m3_matching.manual_tool --import-csv data/labels/manual/<arxiv_id>.csv
python -m src.m3_matching.prepare_dataset --k 1 --max-auto 450 --n-publications-total <N> \
  --staging-dir /content/m3_staging
python -m src.m3_matching.weak_negative --prepared-dir <snapshot> --output-dir <variants>
python -m src.m3_matching.audit_snapshot --prepared-dir <snapshot> --tables-dir <tables>
```

> Mặc định pipeline **không ghi đè** snapshot đã tồn tại; dùng `--overwrite` để backup bản cũ rồi thay.
> Output ghi qua **staging** (local nếu truyền `--staging-dir`), kiểm tra sâu schema/types/label/feature/
> duplicate/partition rồi copy + verify hash trước khi rename sang output. Có **lock** theo `final_dir`
> để tránh 2 run ghi cùng snapshot. `dataset_report.json` có hash input (gồm raw DOI) và labels
> trước/sau; `manifest.json` là completion manifest bền vững.

Use three `review_status` values: `match`, `no_match`, and `unknown`. Set `match` when the true candidate is in the pool. Set `no_match` when none of the candidates is correct; keep the true ID in `groundtruth_arxiv_id` if it is known but outside the pool, otherwise leave GT blank. Use `unknown` when unresolved. Suggested IDs are never copied automatically. `unknown` is not evidence of a negative match and must not be converted to `no_match`.

## Thứ tự nên code

```text
cleaning.py      → chuẩn hóa title/author/year
labelling.py     → ground truth (manual + auto) + kiểm quota
features.py      → vector cặp (bib, ref) — nhớ viết lý do từng feature
split.py         → chia THEO PAPER, không theo từng entry
model.py         → train + predict_top5
evaluate.py      → MRR@5
tables.py        → PredictionRow
pipeline.py      → nối
export_hf.py     → Parquet + README YAML
analyze.py       → số poster
```

---

## Labelling — đọc kỹ, dễ thiếu điểm

Ghép **trong cùng publication** thôi (bib của paper A không khớp ref của paper B).

**Manual (người gán):**

- ≥ **5** publications
- Mỗi paper manual ≥ **20** entry đã gán
- Tổng entry đã gán (manual pool) ≥ **100**

**Auto (regex / similarity, code trong `auto_match_one`):**

- ≥ **10%** số publication **ngoài** nhóm manual
- Paper được chọn auto: phải gán **mọi** BibTeX entry của paper đó

File (không commit nếu chứa data lớn; format bắt buộc ghi rõ — đã chốt):

`data/labels/manual/{arxiv_id}.json`

```json
[
  {"citation_key": "vaswani2017", "groundtruth_arxiv_id": "1706.03762", "label_status": "match", "source": "manual"},
  {"citation_key": "someBook", "groundtruth_arxiv_id": null, "label_status": "no_match", "source": "manual"},
  {"citation_key": "other", "groundtruth_arxiv_id": null, "label_status": "auto_no_match", "null_reason": "no_match_meets_heuristic_threshold", "source": "auto"}
]
```

- `source`: chỉ `manual` hoặc `auto`
- `groundtruth_arxiv_id`: arXiv ID của ref đúng, hoặc `null` nếu chưa xác định được GT
- `label_status`: manual dùng `match`, `no_match`, `unknown`; automatic dùng `match` hoặc `auto_no_match`.
- `auto_no_match` là quyết định heuristic rằng không candidate nào vượt tiêu chí matching; nó tạo hàng toàn `0` và có thể chứa false negative. `null_reason` giữ lý do matcher không chọn candidate để kiểm toán.
- Automatic matcher chạy và lưu kết quả cho **mọi** BibTeX entry trong publication được chọn. Nhãn automatic là nhãn heuristic, không phải xác nhận thủ công. Nhóm manual vẫn dùng `unknown` cho entry chưa kết luận; `unknown` không sinh pairs.

---

## Split (theo publication)

| Tập | Gồm |
| --- | --- |
| **test** | 1 paper **manual** + 1 paper **auto** |
| **valid** | 1 paper **manual** + 1 paper **auto** |
| **train** | mọi paper labeled còn lại |

Chỉ paper nằm trong 3 tập này mới có hàng ở bảng `predictions`. Paper unlabeled → không xuất.

---

## Metric MRR@5 (test, 2 papers ở trên)

\[
\mathrm{MRR@5} = \frac{1}{|Q|} \sum_i \frac{1}{\mathrm{rank}_i}
\]

- `rank_i` = vị trí GT trong top-5 (`cand_1` = hạng 1)
- GT không nằm top-5 → điểm entry đó = **0**
- `MRR@5 (evaluated)`: \(|Q|\) = query có GT đã xác nhận **và nằm trong candidate pool**
- `MRR@5 (strict)`: \(|Q|\) = query đã có nhãn kết luận trên test; manual `no_match`, automatic `auto_no_match`, và GT ngoài pool tính 0, còn manual `unknown` bị loại khỏi mẫu số và báo riêng
- Luôn báo kèm `n_evaluated`, `n_labeled`, `candidate_coverage`; không báo MRR như thể đã đánh giá toàn bộ query nếu `unknown` bị loại khỏi pairs

Được phép post-process (lọc trùng candidate, boost DOI exact, …).

Nhóm dùng LLM / pretrained model sẽ bị chấm **tách** nhóm chỉ dùng model cổ điển — ghi rõ trên poster.

---

## Từng file / từng hàm

### `cleaning.py`

| Hàm | Code cái gì |
| --- | --- |
| `normalize_title` | lower, bỏ punct dư, optional stopword; giải mã accent LaTeX (`Schr\"{o}dinger` → `schrodinger`) |
| `normalize_authors` | `Vaswani, Ashish` vs `Ashish Vaswani` → cùng dạng (last name + initials), giữ tiền tố họ (`van der Berg`) |
| `normalize_year` | int / `"2017"` / ISO → `int` hoặc `None` |
| `normalize_doi` | bỏ tiền tố `https://doi.org/`, `doi:` → cùng dạng để so khớp |
| `prepare_bibtex_record` / `prepare_reference_record` | Thêm field `*_norm` (gồm `doi_norm`), **không** sửa bảng gốc |

### `labelling.py`

| Hàm | Code cái gì |
| --- | --- |
| `auto_match_one` | Heuristic: DOI → title giống → fuzzy (rapidfuzz) + overlap author. Chỉ refs **cùng** paper. Trả `ref_arxiv_id` hoặc `None` |
| `auto_label_publication` | Chạy matcher cho **mọi** bib entry của 1 paper |
| `match_rule_one` | Trả `(ref_arxiv_id, rule)` — dùng cho rule counts |
| `count_match_rules` | Đếm entry theo luật (explicit/doi/title/fuzzy/ambiguous/no_match), read-only |
| `load_labels` / `save_labels` | json như trên |
| `validate_label_quota` | Raise nếu thiếu 5 papers / **20 cặp match in-pool**/paper / **100 cặp match** tổng / 10% auto; GT ngoài candidate pool và `no_match`/`unknown` không tính quota; manual file rỗng vẫn bị tính là manual 0 match; `match` thiếu GT hoặc key ngoài BibTeX bị reject |

### `features.py` — bắt buộc giải thích từng feature (README + poster)

Được dùng **hierarchy M2** (câu chứa `\cite{key}`, heading gần nhất, số lần cite).

| Hàm | Code cái gì |
| --- | --- |
| `title_similarity` | 0..1 (Levenshtein / Jaccard / TF-IDF cosine) |
| `author_overlap` | Jaccard last names |
| `year_distance` | `abs(y1-y2)`; thiếu năm → sentinel, ghi rõ |
| `cite_context_features` | Optional từ cây M2 |
| `pair_feature_vector` | Ghép thành list[float] **cố định** |
| `feature_names` | Tên cột **khớp** vector — đừng lệch |

Gợi ý tối thiểu (phải viết “ý tưởng” khi implement): title giống nhau thường cùng paper; author overlap giảm false positive cùng title; year loại bản preprint lệch thập kỷ.

### `split.py`

`split_publications` → `dict[arxiv_id, "train"|"valid"|"test"]`. Tách manual/auto theo field `source`. `seed` để reproduce.

### `model.py`

Paradigm do nhóm chọn (classification cặp / ranking / …) — ghi poster.

| Hàm | Code cái gì |
| --- | --- |
| `build_candidate_matrix` | keys, ref ids, matrix 0/1; GT không có trong refs → hàng 0 |
| `train_model` | X,y từ `pair_feature_vector`; sklearn; lưu `data/tables/model_m3.joblib` (gitignore) |
| `predict_top5` | Score mọi ref cùng paper, sort, cắt 5, pad `None` nếu `n<5` |

### `evaluate.py`

| Hàm | Code cái gì |
| --- | --- |
| `reciprocal_rank` | `1/rank` hoặc `0` |
| `mrr_at_k` | Trung bình trên `|Q|` |
| `evaluate_split` | MRR@5 (+ optional hit@1/@5) → nhét `metrics_m3.json` |

### `tables.py`

`build_prediction_row`: pad/cắt đúng `cand_1`…`cand_5`.  
`write_predictions_table`: `data/tables/predictions.jsonl`.

Cột: `arxiv_id`, `partition`, `citation_key`, `groundtruth_arxiv_id` (nullable), `cand_1`…`cand_5` (nullable).

### `export_hf.py` — nộp data cuối

```text
data/hf_dataset/README.md          # YAML configs, KHÔNG custom loading script
data/hf_dataset/data/papers/*.parquet
data/hf_dataset/data/references/*.parquet
data/hf_dataset/data/elements/*.parquet
data/hf_dataset/data/hierarchy/*.parquet
data/hf_dataset/data/bibtex/*.parquet
data/hf_dataset/data/predictions/*.parquet
```

Card YAML (mỗi bảng một `config_name`, `path: data/<tên>/*.parquet`, `split: train`).  
Cột phẳng. Upload Hub theo hướng dẫn Lab Instructors (M3 mới nộp dataset).

### `pipeline.py` / `run_m3.py` / `analyze.py`

`run_milestone3`: label → split/train → predict mọi labeled entry → MRR test → ghi predictions → export HF.  
`--export-only`: chỉ đóng gói parquet nếu tables đã có.

---

## Việc **không** làm ở M3

- Không đổi schema 6 bảng.
- Không nhét nested JSON vào Parquet.
- Không đưa paper unlabeled vào `predictions`.
- Poster A2 + Jupyter Book = việc nhóm khác / file khác, không nằm trong stub này.

## Xong M3 khi nào?

- [ ] `validate_label_quota` pass
- [ ] Split đúng 1+1 test, 1+1 valid
- [ ] Mỗi labeled entry có đúng 1 GT hoặc `null`
- [ ] Test in ra MRR@5
- [ ] 6 thư mục parquet + dataset card YAML
- [ ] Poster/README liệt kê **từng feature và lý do**

---

> Phần trên giữ nguyên nội dung và hướng dẫn thiết kế M3 ban đầu.
> Phần dưới trình bày pipeline M3 Machine Learning & Evaluation đã triển khai cho phần Người 2.

## Machine Learning & Evaluation (Người 2)

### Bài toán, đầu vào và đầu ra

Người 1 bàn giao dữ liệu cặp cùng nhãn và 14 features đã tính sẵn. Người 2
thực hiện **pointwise binary classification**: phân loại khớp/không khớp cho
từng cặp, sau đó dùng điểm dự đoán để xếp hạng references. Phần Modeling
không tính lại features, gán lại nhãn hoặc bổ sung candidate references.

Một row là một cặp BibTeX–reference trong cùng publication. Query key
`(arxiv_id, citation_key)` chỉ định danh và gom nhóm ứng viên; `ref_arxiv_id`
định danh candidate. Đầu vào mô hình chỉ gồm **13 features số** dưới đây,
loại `doi_match` khỏi 14 features nguồn. `label = 0/1` là nhãn huấn luyện;
IDs, citation key, label và `groundtruth_arxiv_id` không phải scoring features.

```text
title_levenshtein, title_token_sort, title_token_set, title_jaccard,
title_exact, title_len_diff_ratio, author_jaccard, author_first_match,
author_any_match, year_diff, year_exact, year_missing, cite_count
```

LR13 và LightGBM13 trả xác suất thuộc lớp khớp qua `predict_proba`. Sau dự
đoán, ứng viên được gom theo query key, xếp điểm giảm dần và lấy tối đa năm
`ref_arxiv_id`. Khi đồng điểm, giữ thứ tự pair gốc ổn định; query có dưới năm
ứng viên được pad `null`. Bản xuất cuối dùng LR13, có **795.725 rows**, mỗi
row/query trên Train, Validation hoặc Test, trong `predictions.parquet` với
đúng **9 cột**:

```text
arxiv_id, partition, citation_key, groundtruth_arxiv_id,
cand_1, cand_2, cand_3, cand_4, cand_5
```

Bản nộp không dùng DOI để boost thứ hạng sau mô hình. Ghi chú “Được phép
post-process” trong phần thiết kế ban đầu ở trên không phải bước đã áp dụng trong bản nộp.

### Các phương pháp

| Phương pháp | Vai trò và cách tính điểm |
| --- | --- |
| B1 — Title similarity | Baseline đơn giản: `title_levenshtein`. |
| B2 — Weighted heuristic | Baseline kết hợp: `0.7*title_levenshtein + 0.2*author_jaccard + 0.1*year_exact`, trọng số cố định. |
| LR13 — Logistic Regression | Mô hình chính, ước lượng xác suất khớp từ 13 features đã chuẩn hóa. |
| LightGBM13 — GBDT | Mô hình đối chứng phi tuyến, dùng cây quyết định tăng cường gradient (GBDT) trên 13 features. |

`StandardScaler` chỉ học thống kê từ Train; Logistic Regression học trên
features đã chuẩn hóa. Pipeline lưu scaler để áp dụng cùng phép biến đổi khi
dự đoán. **LR13 được chốt làm mô hình chính trước khi đánh giá Test.**
LightGBM13 cũng đã được huấn luyện và đánh giá, nhưng không dùng để xuất
predictions cuối. B1/B2 là điểm heuristic, không phải xác suất do classifier học.

### Quy mô và cách xử lý dữ liệu

Snapshot bản nộp gồm **5 ranges**, chia theo publication: mọi query và pair
của một publication chỉ thuộc một partition, không chia ngẫu nhiên từng pair.

| Partition | Publications | Candidate pairs | Queries |
| --- | ---: | ---: | ---: |
| Train | 18.638 | 23.392.306 | 795.423 |
| Validation | 2 | 28.208 | 248 |
| Test | 2 | 4.512 | 54 |
| Tổng | **18.642** | **23.425.026** | **795.725** |

Nguồn là năm full `dataset_pairs.parquet` trong
`data/m3/inputs/range_{1..5}/`. Prepare đọc Parquet theo batch và
kiểm SHA256 theo [manifest đã khóa](../../configs/m3_ml/split_manifest.json).
Trainer dùng `numpy.memmap`, mảng trên đĩa, cùng xử lý từng batch để giảm nhu
cầu nạp toàn bộ Train vào RAM. Scaler học theo batch; bước fit của thư viện
vẫn có thể cấp phát bộ nhớ nội bộ, không bảo đảm mọi bước hoàn toàn ngoài RAM.

### Kết quả thực nghiệm và MRR@5

Các giá trị sau được đọc từ [model lock/Validation](../../submission/m3_ml/model_lock.json)
và mục `by_method` của [Test JSON](../../submission/m3_ml/test_metrics.json),
không tính lại Test và không lấy từ các thí nghiệm lịch sử:

| Phương pháp | Validation MRR@5 | Test MRR@5 |
| --- | ---: | ---: |
| B1 | 0.582661 | 0.833333 |
| B2 | 0.585685 | 0.833333 |
| LR13 | **0.588710** | 0.833333 |
| LightGBM13 | 0.586694 | 0.833333 |

LR13 có MRR@5 cao nhất trên Validation, nhưng chỉ hơn B2 khoảng **0.003024**.
Cả bốn phương pháp đạt cùng MRR@5 trên Test; **không có bằng chứng LR13 vượt
baseline trên Test**. Test metrics của từng phương pháp đều có trong JSON,
không suy từ kết quả LR13. Cùng MRR không đồng nghĩa mọi danh sách candidates
hoặc thứ hạng đều giống nhau.

Validation có **146 Positive queries và 102 GT-null queries**; Test có **45
Positive queries và 9 GT-null queries**. Với mỗi query, reciprocal rank (RR)
là `1/rank` nếu GT xuất hiện ở vị trí 1–5, bằng 0 nếu GT ngoài Top-5, ngoài
candidate pool hoặc là `null`. MRR@5 là trung bình RR trên **toàn bộ queries
đã gán nhãn**, gồm GT-null. Do đó GT-null làm giảm MRR ngay cả khi mọi Positive
đều được xếp Top 1; ví dụ Test có `45/54 = 0.833333` và Positive-only MRR = 1
cho cả bốn phương pháp. Đây không phải accuracy hay khả năng từ chối ghép cặp.

### Chạy và tái lập

Dùng [runner PowerShell](../../run_m3_ml.ps1) từ repository root,
với năm nguồn đúng SHA256 và môi trường cài theo
[README kỹ thuật ML](../../docs/m3_ml/README.md). Thứ tự phase:
`check → prepare → train → test → export → audit`.

| Phase | Chức năng / implementation |
| --- | --- |
| `check` | Chỉ kiểm split và năm source SHA256, không tạo output. |
| `prepare` | [Prepare](../../src/m3_matching/ml/prepare.py): tạo snapshot theo split đã khóa. |
| `train` | [Train/Validate](../../src/m3_matching/ml/train_validate.py): fit LR13/LightGBM13, so sánh Validation với B1/B2 và lưu pre-Test model lock. |
| `test` | [Test/Export](../../src/m3_matching/ml/evaluate_export.py): kiểm model lock, dataset/model hashes trước đánh giá Test. |
| `export` | Cùng module Test/Export, dùng LR13 xuất Top-5 cho toàn bộ queries trong split. |
| `audit` | [Handoff](../../src/m3_matching/ml/audit.py): kiểm hash, schema, query uniqueness, partition và provenance; không tính lại MRR. |

Các lệnh dưới đây dành cho lúc cần tái lập, chọn **RunId mới** và không ghi đè
outputs đã PASS. Từ `prepare` trở đi thực sự tạo dữ liệu, train hoặc evaluate;
đọc kết quả hiện có không cần chạy lại chuỗi này.

```powershell
.\run_m3_ml.ps1 -Phase check
.\run_m3_ml.ps1 -Phase prepare -RunId run_01
.\run_m3_ml.ps1 -Phase train   -RunId run_01
.\run_m3_ml.ps1 -Phase test    -RunId run_01
.\run_m3_ml.ps1 -Phase export  -RunId run_01
.\run_m3_ml.ps1 -Phase audit   -RunId run_01
```

`all` gọi năm phase từ Prepare đến Audit; thêm `-DryRun` để chỉ xem lệnh dự
kiến. Mặc định runner là `check`. Công cụ khởi tạo snapshot không phải phase vận hành; split và
manifest có sẵn trong Git. Không dùng `src.m3_matching.run_m3` cho workflow này.

### Giới hạn thực nghiệm

- Automatic Ground Truth có thể phụ thuộc DOI/title/author/year. Loại
  `doi_match` khỏi features không chứng minh đã hết thiên lệch nhãn.
- GT-null nhận RR = 0; hệ thống vẫn xếp hạng ứng viên, chưa có cơ chế
  abstention (từ chối ghép khi không có match). Work đúng có thể ngoài pool.
- Test publications từng được đánh giá trong V1, nên không phải blind
  holdout hoàn toàn mới; không dùng Test để chọn lại model/features/weights.
- Nguồn nhãn của **120 Train publications** còn cần xác minh với data owner.
- Nhóm cần đối chiếu quota holdout theo số thành viên `k` với statement;
  snapshot hiện giữ 1 manual + 1 auto ở mỗi Valid/Test, tương ứng `k=1`.
- Handoff predictions PASS không đồng nghĩa đã công bố đủ sáu bảng trên
  Hugging Face. Chưa có bằng chứng xuất bản dataset public; phần tích hợp và
  upload thuộc người phụ trách, xem [checklist HF](../../docs/huggingface/README.md).

### Tài liệu và bằng chứng chính thức

| Nguồn | Nội dung kiểm chứng |
| --- | --- |
| [README kỹ thuật M3 Machine Learning & Evaluation](../../docs/m3_ml/README.md) | Cài đặt, parameters, feature order, batches/memmap và lệnh chi tiết. |
| [Prepared manifest](../../submission/m3_ml/prepared_manifest.json) | Quy mô pairs/queries/publications từng partition và source hashes. |
| [Pre-Test model lock](../../submission/m3_ml/model_lock.json) | LR13 primary trước Test, hai model hashes, 13 features và Validation metrics. |
| [Test metrics](../../submission/m3_ml/test_metrics.json) | Kết quả cả bốn phương pháp, Positive/GT-null counts và nguồn manual/auto. |
| [Predictions manifest](../../submission/m3_ml/predictions_manifest.json) | 795.725 rows, 9 cột, LR13 model hash và predictions checksum. |
| [Handoff audit](../../submission/m3_ml/handoff_audit.json) | PASS về hash/schema/query/partition; không train hoặc tính lại Test MRR. |
