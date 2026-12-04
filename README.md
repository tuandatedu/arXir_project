# arXiv Project — BibTeX–Reference Matching

Dự án Intro to Data Science gồm ba milestone: thu thập tài liệu arXiv và
references (M1), phân tích LaTeX/BibTeX (M2), rồi ghép từng BibTeX entry với
reference có arXiv ID trong cùng publication (M3). Chia sẻ theo milestone và
pipeline dùng chung; riêng dữ liệu nộp cuối cùng được trích theo dải ID của
từng thành viên.

[Statement M3 chính thức](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/)
quy định Top-5, MRR@5 và sáu bảng Parquet của dataset cuối cùng.

## Phân công và tài liệu

| Phần | Code / trách nhiệm | Tài liệu |
| --- | --- | --- |
| M1 | `src/m1_crawling/`: metadata, mọi version `.tex/.bib`, references Semantic Scholar | [README M1](src/m1_crawling/README.md) · [Tài liệu bổ sung](docs/m1/README.md) |
| M2 | `src/m2_parsing/`: đường biên dịch, hierarchy, cleanup, BibTeX và dedup | [README M2](src/m2_parsing/README.md) |
| M3 | `src/m3_matching/`: dữ liệu cặp, huấn luyện, đánh giá và Top-5 | [README M3](src/m3_matching/README.md) · [Hướng dẫn chuẩn bị dữ liệu](src/m3_matching/MATCHING_M3.md) |
| Utils / schema | `src/common/`: ID, I/O, schema phẳng và đo tài nguyên | [README chung](src/common/README.md) |
| Hugging Face | Thành viên xuất bản tích hợp năm bảng M1/M2 với `predictions` của ML | [Checklist + dataset card](docs/huggingface/README.md) |

Luồng đọc: README này tổng quan M1–M3 → README Milestone 3 trong bảng trên,
trình bày đầy đủ Data Preparation và Machine Learning & Evaluation → tài liệu
kỹ thuật M3 Machine Learning & Evaluation được liên kết từ README Milestone 3 khi cần chi tiết ML.

`M3-feature` là nhánh nguồn cho Cleaning, Labeling và Feature Engineering.
`M3-model` tiếp nhận các bảng cặp đã khóa từ quy trình đó để huấn luyện, đánh
giá và xuất dự đoán. Candidate pool chỉ gồm references có arXiv ID hợp lệ.

Xem [mục lục notebooks](notebooks/README.md) để chạy các bước chuẩn bị dữ liệu
của từng milestone trên Colab.

Quy trình M3 hiện hành:
`Cleaning → Labeling → 14 Features → Chọn 13 Features → Train LR13/LightGBM13 → Validation → Test → Top-5 Predictions`.
LR13 là mô hình chính, LightGBM13 là đối chứng phi tuyến; cả hai đã được huấn
luyện trên Train và đánh giá trên Validation/Test. B1/B2 là baselines không
cần huấn luyện. [Runner M3 Machine Learning & Evaluation](run_m3_ml.ps1) vận hành phần ML
từ Prepare theo split đã khóa đến đánh giá và xuất predictions bằng LR13.

## Cài đặt

Python 3.10 trở lên. Từ thư mục gốc project:

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r src/requirements.txt
```

Nếu chỉ chạy M2, có thể cài `python -m pip install -r src/m2_parsing/requirements.txt`.
Key Semantic Scholar có thể đặt trong biến môi trường `S2_API_KEY` khi chạy M1.
Không đưa key, `assigned_ids.txt` hay dữ liệu chạy vào Git.

## Môi trường

Code ML dùng Python **3.11+**; môi trường kiểm thử ngày 30/11/2026 là
**CPython 3.13.16 / Windows x64**. Dùng đúng phiên bản thư viện khi nạp model
đã lưu. File pin dưới đây ghi môi trường kiểm thử hiện tại, không khẳng định
mọi run lịch sử đều được huấn luyện với cùng toàn bộ phiên bản đó.

```powershell
py -3.13 -m venv .venv
# Chỉ ML/evaluation từ pair datasets có sẵn:
.\.venv\Scripts\python.exe -m pip install -r requirements-m3-ml.txt
# Để khớp môi trường kiểm thử hiện tại trên Python 3.13:
# .\.venv\Scripts\python.exe -m pip install -r requirements-m3-ml-tested.txt
```

Nếu làm cả M1/M2 và phần chuẩn bị dữ liệu M3:

```powershell
.\.venv\Scripts\python.exe -m pip install -r src/requirements.txt -r requirements-m3-ml.txt
```

ML cần NumPy, pandas, PyArrow, scikit-learn, joblib và LightGBM 4.7.0;
pytest phục vụ kiểm thử. Runner tự ưu tiên `.venv\Scripts\python.exe`, không
bắt buộc activate. Nếu máy chặn `.ps1`, có thể dùng `powershell.exe -NoProfile
-ExecutionPolicy Bypass -File ...` cho riêng tiến trình chạy, không đổi policy
của hệ thống. Không commit API keys, dữ liệu, model `.joblib` hoặc `outputs/`.

## Cấu trúc và input

```text
src/{common,m1_crawling,m2_parsing,m3_matching}/  # phần của các thành viên
src/m3_matching/ml/                            # Prepare, Train/Validate, Test/Export, Audit
configs/m3_ml/                                 # CSV split + manifest SHA256 bất biến
docs/m3_ml/                                    # hướng dẫn ML chính thức
docs/huggingface/                              # checklist cho thành viên xuất bản
submission/m3_ml/                              # một bộ kết quả chính thức; Parquet/model local-only
data/m3/inputs/range_{1..5}/dataset_pairs.parquet # năm input được cung cấp riêng
outputs/m3_ml/<RunId>/                          # output khi tái lập, không có trong Git
```

M1/M2 tạo `papers`, `references`, `elements`, `hierarchy`, `bibtex`;
thành viên M3 dữ liệu tạo nhãn và pair features. Input ML là **năm file đầy đủ
`dataset_pairs.parquet`**, không dùng năm `train_pairs.parquet` của các split cũ.
Link nguồn, kích thước và SHA256 nằm trong
[manifest](configs/m3_ml/split_manifest.json).
Các đường dẫn Windows trong manifest là lịch sử của máy chạy; trên máy khác
đặt file cùng nội dung vào cấu trúc trên. Không sửa hash để chấp nhận file khác.

### Phân tích dữ liệu M3 (README/poster)

Notebook [`notebooks/m3/M3_matching.ipynb`](notebooks/m3/M3_matching.ipynb) sinh các biểu đồ
phân tích vào `prepared_dataset_<RUN_ID>/`: `label_balance.png`, `manual_match_per_paper.png`,
`auto_rule_counts.png`, `poster_feature_distribution.png` (14 feature), `feature_correlation.png`,
`missing_metadata.png`, `global5_label_balance.png`. Quota manual tính theo **cặp match in-pool**
(≥5 paper, mỗi paper ≥20; GT ngoài candidate pool không tính; `no_match`/`unknown` không tính).
`unknown.parquet` tách riêng entry chưa xác định reference (không vào train/valid/test);
`auto_abstentions.parquet` tách các entry `auto_no_match` (heuristic abstention) để audit;
`dataset_report.json` giữ số liệu kiểm toán, `manifest.json` + `schema.json` khóa input/label/output.
`generate_training_dataset` ghi pairs **theo từng publication** (streaming Parquet) và stream
`elements.jsonl` từ ZIP, nên RAM thấp khi mở rộng candidate pool. Pipeline ghi staging ở local
(`--staging-dir`, nên dùng `/content/...` trên Colab), verify hash rồi mới copy/rename sang Drive;
mặc định **không ghi đè** snapshot cũ (`--overwrite` để thay, có backup + lock).
`dataset_report.json` ghi hash bibtex/references/raw DOI/elements và labels trước/sau.
Biến thể thực nghiệm: `python -m src.m3_matching.weak_negative` (drop/downweight weak negatives)
và `create_doi_ablation_variant` (zero `doi_match`); audit độc lập:
`python -m src.m3_matching.audit_snapshot`.
Chi tiết: [hướng dẫn matching](src/m3_matching/MATCHING_M3.md).

## Chạy thực tế theo thứ tự

1. Thành viên M1 chạy workflow arXiv/S2 trong README M1, bàn giao source và bảng
   metadata. Với danh sách ID cục bộ, CLI nhận file UTF-8 có một arXiv ID mỗi dòng:

   ```powershell
   .\.venv\Scripts\python.exe -m src.m1_crawling.run_m1 --ids assigned_ids.txt
   ```

   `run_arxiv_only --help` là CLI crawler thực có; không đồng nhất
   crawler arXiv với việc đã chạy cả Semantic Scholar.
2. Thành viên M2 đặt checkpoint/tables đúng cấu trúc và dùng CLI thật:

   ```powershell
   .\.venv\Scripts\python.exe -m src.m2_parsing.run_m2 --init-layout
   .\.venv\Scripts\python.exe -m src.m2_parsing.run_m2 --ranges all --workers 2 --resume --require-references
   ```

   Hoặc dùng [notebook M2](notebooks/m2/M2.ipynb): notebook tự tải code M2 từ
   GitHub vào Colab. Đổi `RANGES` rồi chạy các cell; tài khoản Google cần có
   quyền đọc checkpoint M1 của các range đã chọn. Bài hoặc phiên bản không có
   LaTeX được ghi nhận là empty và bỏ qua phần chuẩn hóa.

3. Thành viên M3 dữ liệu dùng [notebook M3](notebooks/m3/M3_matching.ipynb)
   để chuẩn bị nhãn và 14 features. ML tiếp nhận năm pair datasets đã khóa,
   giữ nguyên GT và pool.
4. Kiểm tra nguồn, rồi chạy từng phase ML với **một RunId mới**:

   ```powershell
   .\run_m3_ml.ps1 -Phase check
   .\run_m3_ml.ps1 -Phase all -RunId run_01 -DryRun
   # Những lệnh sau thực sự tạo dữ liệu/train/evaluate; chỉ chạy khi cần tái lập:
   .\run_m3_ml.ps1 -Phase prepare -RunId run_01
   .\run_m3_ml.ps1 -Phase train   -RunId run_01
   .\run_m3_ml.ps1 -Phase test    -RunId run_01
   .\run_m3_ml.ps1 -Phase export  -RunId run_01
   .\run_m3_ml.ps1 -Phase audit   -RunId run_01
   ```

`train` gồm cả Validation và B1/B2 comparison; `test` kiểm model lock trước
khi đánh giá. `all` tương đương năm phase cuối, **không chạy freeze**, và từ chối
nếu bất kỳ output tương ứng đã tồn tại. Mặc định không truyền phase chỉ chạy
`check`, không train. Config đã có trong Git; công cụ khởi tạo snapshot không phải phase vận hành. Tái lập bằng Prepare từ năm input đúng hash và split đã khóa.
Xem README Milestone 3 và tài liệu kỹ thuật được dẫn từ đó để gọi trực tiếp
từng Python module.

**Không dùng `src.m3_matching.run_m3` làm entrypoint ML:** module đó và exporter
Hugging Face tổng thể vẫn có stub. Hướng dẫn cũ trong tài liệu thành viên không
thay cho runner M3 Machine Learning & Evaluation này.

## MRR@5 chính thức và kết quả V2 lưu trữ

MRR@5 của run mới lấy trung bình trên các query `(arxiv_id, citation_key)`
có đúng một cặp dương và GT trong candidate pool. Match hạng 1–5 nhận
`1/rank`, match hạng 6 trở đi nhận 0. Query không có match hợp lệ được loại
khỏi mẫu số. Nếu không có match nào thì kết quả là `null`. [QA Milestone 3, STT 4](https://docs.google.com/spreadsheets/d/11UDWf52DitCDrV386WkYK0ZySqTGQSCRnEwQ37u9uyQ/edit?gid=1061532440&range=A5:C5)

Số liệu dưới đây giữ nguyên theo quy ước cũ của [run V2 đã khóa](submission/m3_ml/).
Chúng là bằng chứng lịch sử và chưa được tính lại theo STT 4.

| Hạng mục | Kết quả |
| --- | --- |
| Training | 23.392.306 pairs, 795.423 queries |
| Predictions | 795.725 queries trên Train/Valid/Test |
| Validation, 248 queries | B1 0.582661; B2 0.585685; LR13 **0.588710**; LightGBM13 0.586694 |
| Test, LR13 chính | **MRR@5 0.833333**, 54 queries |
| Handoff audit | PASS; schema 9 cột, hash và query counts đã được kiểm |

LR13 đạt MRR@5 cao nhất trên Validation (**0.588710**). Theo
[Test JSON](submission/m3_ml/test_metrics.json), B1, B2, LR13
và LightGBM13 đều đạt **0.833333** trên Test; vì vậy chưa có bằng chứng LR13
vượt baseline trên Test.

LR13 được chọn trước Test. Nhãn tự động có thể dựa vào DOI/title/
author/year; bỏ feature `doi_match` không tự loại hết bias của nhãn.

**Giới hạn bắt buộc công khai:** 120 Train publications chưa xác minh provenance
nguồn nhãn với map trước; Test publications đã từng xuất hiện trong V1 lịch sử,
nên Test không phải blind holdout hoàn toàn mới. Statement nhân số publication
manual/auto holdout theo số thành viên `k`; split này giữ 1 manual +
1 auto mỗi holdout, tương ứng `k=1`. Nhóm phải xác nhận phạm vi chấm `k` trước
nộp, không tự đổi split đã khóa trong đợt chuẩn hóa này.

## Kiểm thử

```powershell
python -m pip install pytest
python -m pytest -q tests
```

Có thể chạy riêng M2 bằng `python -m pytest -q tests/test_m2_*.py` trên shell
hỗ trợ mở rộng wildcard, hoặc chọn các file kiểm thử cụ thể. Riêng phần ML:

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_m3_ml_metrics.py tests/test_m3_ml_contract.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m src.m3_matching.ml.prepare --help
```

Tests dùng dữ liệu giả lập cho hashing, split, labels, stable ranking, Top-5 và
schema; không fit model đầy đủ hoặc tính lại Test thật. `check` kiểm cả năm
SHA256 **trước khi Prepare tạo output**. Byte CSV split được bảo toàn qua Git
bằng `.gitattributes`, kể cả trên Linux.

## Bàn giao

Đầu ra bàn giao chính là `submission/m3_ml/predictions.parquet`, cùng evidence
đã khóa. Outputs tại `outputs/m3_ml/<RunId>/` chỉ dành cho tái lập; không thay
thế bộ kết quả chính thức. Schema và cách tái lập được trình bày trong README
Milestone 3 ở bảng phân công trên.
[MERGE_READINESS.md](MERGE_READINESS.md) ghi KEEP/ARCHIVE/DELETE, tests và việc
phối hợp Hugging Face. Nhánh này **chưa merge vào main**, chưa tuyên bố dataset
đã publish. Thử nghiệm nghiên cứu được lưu ZIP ngoài repository;
[provenance](submission/m3_ml/provenance.json) công khai việc Test đã từng được
xem. Bộ bàn giao hiện tại nằm trong `submission/m3_ml/`, không gồm các ZIP cũ.
