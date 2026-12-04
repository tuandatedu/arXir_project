<h1 align="center">arXir</h1>

<h3 align="center">From Raw LaTeX to Reference Matching</h3>

<p align="center">Thu thập dữ liệu arXiv theo phiên bản, phân tích tài liệu LaTeX và xếp hạng bài báo được trích dẫn.</p>

<p align="center">
  <a href="README.md"><img src="https://img.shields.io/badge/Language-English-2563EB?style=for-the-badge" alt="Language English"></a>
  <a href="README.vi.md"><img src="https://img.shields.io/badge/Ngôn_ngữ-Tiếng_Việt-29695B?style=for-the-badge" alt="Ngôn ngữ Tiếng Việt"></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/pandas-150458?logo=pandas&logoColor=white" alt="pandas">
  <img src="https://img.shields.io/badge/NumPy-013243?logo=numpy&logoColor=white" alt="NumPy">
  <img src="https://img.shields.io/badge/scikit--learn-F7931E?logo=scikitlearn&logoColor=white" alt="scikit-learn">
  <img src="https://img.shields.io/badge/LightGBM-298755" alt="LightGBM">
  <img src="https://img.shields.io/badge/Hugging_Face-FFD21E?logo=huggingface&logoColor=black" alt="Hugging Face">
</p>

<p align="center"><b>Introduction to Data Science · Group 06 · FIT, HCMUS</b></p>

<p align="center">
  <a href="https://hdduong160506.github.io/introds-team06-report/">Project report</a> ·
  <a href="figures/poster.pdf">Research poster</a> ·
  <a href="notebooks/README.md">Notebooks</a> ·
  <a href="#cài-đặt-và-chạy">Cài đặt và chạy</a>
</p>

---

## Tổng quan

**arXir** gồm ba milestone: **M1 thu thập dữ liệu**, **M2 phân tích LaTeX theo cấu trúc phân cấp** và **M3 so khớp tài liệu tham khảo**. Hệ thống lưu các phiên bản bài báo, tái sử dụng nội dung trùng và ghép BibTeX với ứng viên trong cùng publication.

[Poster nghiên cứu](figures/poster.pdf) báo cáo **25.000 bài báo**, **907.856 references** và **23.513.336 cặp BibTeX–reference**. Các kết quả dưới đây được tổng hợp từ poster, không phải kết quả chạy lại checkout hiện tại.

## Tính năng

- 📥 **Thu thập có thể tiếp tục** với checkpoint, quản lý phiên bản, recovery chọn lọc và cache Semantic Scholar.
- 🧩 **Phân tích tài liệu** thành heading, câu, công thức, hình, bảng và bibliography.
- ♻️ **Khử trùng lặp giữa phiên bản** bằng ID nội dung dùng chung và cạnh hierarchy riêng.
- 🔎 **So khớp references** bằng tiêu đề, tác giả, năm, DOI và tần suất trích dẫn.
- 📊 **Đánh giá có kiểm soát** với split theo publication, che metadata và mở rộng ứng viên.
- 🤗 **Xuất sáu bảng Parquet** gồm papers, references, elements, hierarchy, bibtex và predictions.

## Kiến trúc

### Luồng dữ liệu và so khớp

`mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Assigned<br/>arXiv IDs"] --> B["M1 · Acquire<br/>metadata + versions<br/>+ S2 references"]
    B --> C["M2 · Parse LaTeX<br/>hierarchy + BibTeX<br/>+ deduplication"]
    B --> D["M3 · Clean + label<br/>same-paper<br/>candidate pairs"]
    C --> D
    D --> E["14 features<br/>score candidates<br/>+ rank Top-5"]
    E --> F["MRR@5<br/>six Parquet tables<br/>+ report"]
`

Ứng viên chỉ được tạo trong cùng publication. Train, Validation và Test không dùng chung publication. Nhãn unknown được kiểm tra riêng và loại khỏi dữ liệu đánh giá thay vì chuyển thành negative.

### M1 · Thu thập và khôi phục

`mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Discover<br/>metadata batches<br/>up to 80 IDs"] --> B["Retrieve<br/>every revision<br/>v1 to vN"]
    B --> C["Filter source<br/>keep .tex + .bib<br/>64 MiB stream cap"]
    C --> D["Checkpoint<br/>50-ID batches<br/>+ status manifests"]
    D --> E["References<br/>Semantic Scholar<br/>cache + raw metadata"]
    D --> F["Selective recovery<br/>retry failed versions"]
    F --> B
`

Hệ thống lấy mọi revision, giữ file `.tex` và `.bib`, lưu checkpoint theo batch 50 ID. Recovery giữ phiên bản thành công và thử lại phần lỗi. Không có LaTeX được ghi nhận riêng với lỗi kỹ thuật. Metadata references, bao gồm DOI, được giữ cho M3.

### M2 · Phân cấp và dùng chung nội dung

`mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Version 1<br/>document root"] --> B["Heading A<br/>Introduction"]
    C["Version 2<br/>document root"] --> D["Heading B<br/>Background"]
    B --> E["Shared sentence ID<br/>identical cleaned text"]
    D --> E
    E --> F["Store content once<br/>preserve per-version<br/>parent edges"]
`

Parser tìm tài liệu gốc rồi theo input/include đang hoạt động. Khi tách câu, hệ thống bảo vệ công thức, chữ viết tắt, URL và số thập phân. Bibliography được xử lý riêng, acknowledgements và phụ lục vẫn được giữ. Nội dung giống nhau dùng chung ID nhưng mỗi phiên bản giữ cạnh cha riêng.

### M3 · Chuỗi gán nhãn tự động

`mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#EEE9FF", "primaryBorderColor": "#A78BFA", "primaryTextColor": "#172033", "lineColor": "#555555", "fontFamily": "Arial", "fontSize": "14px"}}}%%
flowchart LR
    A["Unique arXiv ID<br/>exact identifier"] -->|"unresolved"| B["DOI<br/>normalized<br/>exact match"]
    B -->|"unresolved"| C["Exact title<br/>normalized<br/>at least 8 characters"]
    C -->|"unresolved"| D["Fuzzy title<br/>author overlap<br/>+ year checks"]
    D --> E["First valid match<br/>or unresolved<br/>label status"]
`

Thử lần lượt arXiv ID, DOI, tiêu đề chính xác và tiêu đề gần đúng, chuyển bước khi chưa tìm được match hợp lệ. Theo poster, fuzzy title cần độ giống ≥0,88 kèm giao tác giả hoặc ≥0,95, cùng chênh lệch năm ≤1 hoặc thiếu năm. Loại trường hợp chênh điểm dưới 0,05. Mỗi BibTeX có tối đa một positive.

### 14 đặc trưng trong thí nghiệm

| Nhóm | Số lượng | Tín hiệu và ý nghĩa |
| --- | ---: | --- |
| Tiêu đề | 6 | Levenshtein, token sort, token set, Jaccard, exact match, chênh độ dài tương đối |
| Tác giả | 3 | Jaccard họ, trùng tác giả đầu, trùng bất kỳ tác giả |
| Năm | 3 | Chênh năm, trùng năm, cờ thiếu năm |
| DOI | 1 | Trùng `+1`, khác `−1`, thiếu `0` |
| Ngữ cảnh | 1 | Số lần trích dẫn, không thay đổi giữa các ứng viên cùng query |

Poster mã hóa chênh năm khi thiếu là `99`, exact-year là `−1`. Code chuẩn bị dữ liệu trên `main` xử lý thiếu năm khác với thí nghiệm, cần đối chiếu implementation trước khi dùng lại feature matrix.

## Kết quả

Bấm vào hình để xem kích thước đầy đủ.

### M1 · Độ phủ và dung lượng

| Chỉ số | Kết quả báo cáo |
| --- | ---: |
| Metadata | 25.000 / 25.000 bài |
| Bài có source | 23.695 / 25.000 (94,78%) |
| Tổng phiên bản / có source | 34.557 / 32.825 |
| Semantic Scholar thành công | 24.982 / 25.000 (99,928%) |
| References có / không có arXiv ID | 452.656 / 455.200 |
| Source thô ước lượng → sau lọc | 140,05 → 4,59 GiB |
| Giảm dung lượng source | 96,72% |
| arXiv + S2 sau nén | 2,70 GiB |

<table>
  <tr>
    <td width="50%" align="center"><a href="figures/m1_storage_efficiency.png"><img src="figures/m1_storage_efficiency.png" width="100%" alt="Estimated raw, filtered, and compressed source storage"></a><br><b>Source storage efficiency</b></td>
    <td width="50%" align="center"><a href="figures/m1_reference_coverage.png"><img src="figures/m1_reference_coverage.png" width="100%" alt="References with and without arXiv IDs across five ranges"></a><br><b>Reference coverage by range</b></td>
  </tr>
</table>

Ước lượng source thô dựa trên 52 phiên bản, khoảng 95% là 130,29–160,27 GiB. Khoảng một nửa references không có arXiv ID, là động lực cho thí nghiệm P3.

### M2 · Phân tích và khử trùng lặp

Revision 14 phân tích được **32.645 / 34.560 phiên bản (94,46%)**, với 1.734 empty, 178 partial và 3 failed. Tỷ lệ thành công trên dữ liệu không rỗng là **99,45%**.

| Đầu ra | Trước khử trùng | Sau khử trùng | Giảm |
| --- | ---: | ---: | ---: |
| Elements | 21.134.579 | 16.080.494 | 23,91% |
| BibTeX | 1.297.853 | 956.831 | 26,28% |
| Cạnh hierarchy | — | 20.873.406 | — |

<table>
  <tr>
    <td width="50%" align="center"><a href="figures/m2_deduplication_by_range.png"><img src="figures/m2_deduplication_by_range.png" width="100%" alt="Element and BibTeX deduplication across five ranges"></a><br><b>M2 · Deduplication by range</b></td>
    <td width="50%" align="center"><a href="figures/m3_feature_distribution_range5.png"><img src="figures/m3_feature_distribution_range5.png" width="100%" alt="Title and author feature distributions for positive and negative pairs in Range 5"></a><br><b>M3 · Feature distributions, Range 5</b></td>
  </tr>
</table>

Loại **5.054.085 elements** và **341.022 BibTeX entries** trùng lặp. Cả năm range qua kiểm tra cấu trúc, còn 9.336 bản ghi cần kiểm tra ngữ nghĩa. M2 có nhiều hơn M1 ba version record, vì vậy giữ riêng hai tổng số.

### M3 · Xếp hạng và kiểm tra độ bền

P1 gồm **18.642 publications**, **796.176 queries** và **23.513.336 pairs**, chia theo publication với seed 42. Mỗi holdout có năm paper manual và năm paper auto, một paper mỗi loại cho từng range.

| Tập | Publications | Queries | Pairs | Query có match được đánh giá |
| --- | ---: | ---: | ---: | ---: |
| Train | 18.622 | 795.314 | 23.431.963 | — |
| Validation | 10 | 462 | 39.134 | 315 |
| Test | 10 | 400 | 42.239 | 245 |

**MRR@5** trong poster chỉ tính trên query có ground truth đã biết và nằm trong tập ứng viên. Rank lớn hơn năm nhận điểm 0, query GT-null bị loại. MRR bằng 1 không có nghĩa là đúng toàn corpus hoặc phát hiện tốt no-match.

| Mô hình | P1 Valid | P1 Test | P2 Valid | P2 Test | P3 Valid | P3 Test |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B1 · Title Levenshtein | 0.9043 | 0.9959 | 0.7953 | 0.8935 | 0.9043 | 0.9959 |
| B2 · Title + author + year | 0.9151 | 1.0000 | 0.9164 | 0.9932 | 0.9149 | 0.9973 |
| LR14 | **1.0000** | **1.0000** | 0.9984 | **1.0000** | **1.0000** | **1.0000** |
| LightGBM14 | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **1.0000** |

- **P1 gốc:** chỉ dùng ứng viên có arXiv ID. B2 kết hợp `0.7 × title + 0.2 × author Jaccard + 0.1 × exact year`. Hai mô hình học máy tăng 0,0849 MRR Validation so với B2, tăng 0,1783 trên nhóm manual.
- **P2 che metadata:** che một nhóm trường ở 50,01% query, giữ nhãn, ứng viên và split rồi huấn luyện lại. Trên 123 validation matches bị ảnh hưởng, LR phục hồi +0,0081 MRR và LightGBM +0,0163 so với P1 đóng băng.
- **P3 mở rộng ứng viên:** giữ nguyên mô hình P1, thêm S2 candidates chưa xác minh sau khi lọc alias. Số cặp tăng 67,5% ở Validation và 57,4% ở Test. Hai mô hình giữ rank 1 cho cả 560 known arXiv matches. Ứng viên mới không được coi là negative đã xác minh. P3 chỉ là thí nghiệm trong poster; checkout này chưa có runner P3.

<table>
  <tr>
    <td width="50%" align="center"><a href="figures/m3_three_pipeline_mrr.png"><img src="figures/m3_three_pipeline_mrr.png" width="100%" alt="Validation and Test MRR at five across P1, P2, and P3"></a><br><b>MRR@5 across three experiments</b></td>
    <td width="50%" align="center"><a href="figures/m3_metadata_masking_cross_inference.png"><img src="figures/m3_metadata_masking_cross_inference.png" width="100%" alt="Original, frozen, and retrained scores on 123 affected validation matches"></a><br><b>Metadata masking and retraining</b></td>
  </tr>
  <tr>
    <td width="50%" align="center"><a href="figures/m3_expanded_candidate_pool.png"><img src="figures/m3_expanded_candidate_pool.png" width="100%" alt="Expanded candidate sizes and queries with rank losses"></a><br><b>Candidate expansion and rank losses</b></td>
    <td width="50%" align="center"><a href="figures/poster.pdf"><img src="figures/poster_preview.png" width="48%" alt="Research poster overview, click to open the full PDF"></a><br><b>Full research poster · Open PDF</b></td>
  </tr>
</table>

Nhãn heuristic chia sẻ tín hiệu với mô hình, hai Test papers đã từng được đánh giá và khả năng replay DOI thô của P2 còn hạn chế. Hai stress test chỉ kiểm tra dịch chuyển có kiểm soát. **Chỉ P1 cung cấp predictions chính thức.** Xem [bản tiếng Anh](README.md#results) để đọc cấu hình mô hình chi tiết.

## Cài đặt và chạy

Dùng **Python 3.10+**, chạy từ thư mục gốc repo.

```bash
git clone https://github.com/tuandatedu/arXir_project.git
cd arXir_project
# Dữ liệu M3 + pipeline ML hiện nằm trên nhánh M3-pipeline:
git checkout M3-pipeline
python -m venv .venv
```

```powershell
# Windows PowerShell
.venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
source .venv/bin/activate
```

```bash
python -m pip install -r src/requirements.txt
```

| Phần | Điểm bắt đầu | Hướng dẫn |
| --- | --- | --- |
| M1 | [Notebook crawler](notebooks/m1/M1.ipynb), [Semantic Scholar](notebooks/m1/colab_s2_references.ipynb) | [README M1](src/m1_crawling/README.md) |
| M2 | [Notebook M2](notebooks/m2/M2.ipynb), chỉnh `RANGES` và checkpoint | [README M2](src/m2_parsing/README.md) |
| M3 chuẩn bị dữ liệu | [Notebook M3](notebooks/m3/M3_matching.ipynb), `prepare_dataset` | [Matching M3](src/m3_matching/MATCHING_M3.md) |
| M3 · Pipeline 1 (Original) | `run_m3_pipeline1_original.ps1`, `python -m src.m3_matching.ml_original` | [Hướng dẫn Pipeline 1](docs/m3_pipeline1_original/README.md) |
| M3 · Pipeline 2 (Masking) | `run_m3_pipeline2_masking.ps1`, `python -m src.m3_matching.ml_masking` | [Hướng dẫn Pipeline 2](docs/m3_pipeline2_masking/README.md) |

M1 dùng danh sách ID UTF-8 cục bộ, mỗi dòng một ID. Đặt `S2_API_KEY` nếu có và làm theo hướng dẫn checkpoint, recovery. M2 cần quyền đọc checkpoint M1 của range đã chọn.

Chạy thử phần chuẩn bị dữ liệu M3:

```bash
python -m src.m3_matching.prepare_dataset --demo
```

**Trạng thái trên nhánh M3 đã merge:** đã có cleaning, labeling, trích feature, chuẩn bị pairs và chia split theo publication, cùng hai pipeline ML: **Pipeline 1** (`ml_original/`, LR14 + LightGBM14 trên candidate pool gốc) và **Pipeline 2** (`ml_masking/`, che metadata với cùng split). Code cũ `ml/` (LR13 V2) và `ml_v3/` được giữ để tham chiếu lịch sử. `src/m3_matching/run_m3` vẫn là stub cũ và **không phải** entrypoint ML; dùng runner Pipeline 1/2 bên dưới.

## Pipeline M3

Hai pipeline dùng chung split publication đã khóa (`configs/m3_ml/`), năm input `dataset_pairs.parquet` theo Range và cùng 14 feature (`doi_match`, tiêu đề, tác giả, năm, số trích dẫn). Holdout tách theo publication, MRR@5 lấy trung bình trên các query có match in-pool đã biết.

| Pipeline | Code và runner | Vai trò |
| --- | --- | --- |
| Pipeline 1 · Original | `src/m3_matching/ml_original/`, `run_m3_pipeline1_original.ps1` | LR14 (chính) và LightGBM14 trên candidate pool không đổi |
| Pipeline 2 · Metadata masking | `src/m3_matching/ml_masking/`, `run_m3_pipeline2_masking.ps1` | Che ~50% metadata theo query bằng quy tắc SHA-256 có seed rồi huấn luyện lại LR14/LightGBM14 trên cùng split |
| Legacy · LR13 V2 | `src/m3_matching/ml/`, `run_m3_ml.ps1` | Pipeline LR13 13-feature lịch sử, chỉ giữ để đối chiếu |
| Legacy · V3 | `src/m3_matching/ml_v3/` | Thực nghiệm lịch sử, không phải entrypoint |

Môi trường (Windows x64, CPython 3.13):

```powershell
py -3.13 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r src/requirements.txt -r requirements-m3-ml.txt
& $py -m pip install rapidfuzz==3.14.6 threadpoolctl==3.8.0
```

Input Pipeline 1 nằm ở `data/m3/pipeline1_original_inputs_20261204/` (năm thư mục `range_N`, `drive_sources.json`, `automatic_publications.json` và `source_audit*.json` đã xác minh); metadata Pipeline 2 nằm ở `data/m3/pipeline2_masking_metadata_20261204/`. Cả hai runner nhận `check`, `prepare`, `train`, `test`, `export`, `audit`, `all` và dừng ở gate lỗi đầu tiên.

```powershell
# Pipeline 1 — Original
.\run_m3_pipeline1_original.ps1 -Phase check -InputDir data/m3/pipeline1_original_inputs_20261204 -SourceAudit <source_audit.json>
.\run_m3_pipeline1_original.ps1 -Phase all -InputDir data/m3/pipeline1_original_inputs_20261204 -SourceAudit <source_audit.json> -RunDir outputs/m3_ml_original/<RunId>

# Pipeline 2 — Metadata masking (dùng run Pipeline 1 đã khóa làm baseline)
.\run_m3_pipeline2_masking.ps1 -Phase check -InputDir data/m3/pipeline1_original_inputs_20261204 -MetadataDir data/m3/pipeline2_masking_metadata_20261204 -BaselineRun outputs/m3_ml_original/<RunId> -Policy configs/m3_pipeline2_masking/masking_policy.json -Report <preflight.json>
.\run_m3_pipeline2_masking.ps1 -Phase all -InputDir data/m3/pipeline1_original_inputs_20261204 -MetadataDir data/m3/pipeline2_masking_metadata_20261204 -BaselineRun outputs/m3_ml_original/<RunId> -Policy configs/m3_pipeline2_masking/masking_policy.json -Report <preflight.json> -RunDir outputs/m3_ml_masking/<RunId>
```

`check` đối chiếu SHA-256 năm input với `configs/m3_ml/split_manifest.json` trước khi ghi output; không sửa hash để chấp nhận file khác. Không dùng split riêng theo Range cho hai pipeline này. Xem [bản đồ workspace](docs/m3_pipeline_index.md) để biết phân công và nơi lưu artifact.

## Dữ liệu và kiểm thử

```text
arXir_project/
├── src/
│   ├── common/              Cấu hình và schema dùng chung
│   ├── m1_crawling/         Thu thập, checkpoint, recovery, references
│   ├── m2_parsing/          Phân tích LaTeX, hierarchy, khử trùng lặp
│   ├── m3_matching/         Cleaning, labels, features, pair datasets, audit
│   │   ├── ml_original/     Pipeline 1 · Original LR14/LightGBM14
│   │   ├── ml_masking/      Pipeline 2 · Metadata masking
│   │   ├── ml/              ML và đánh giá LR13 V2 lịch sử
│   │   └── ml_v3/           Thực nghiệm V3 lịch sử
│   └── requirements.txt
├── configs/                 Split, manifest và masking policy đã khóa
├── run_m3_pipeline1_original.ps1
├── run_m3_pipeline2_masking.ps1
├── run_m3_ml.ps1            Runner LR13 V2 lịch sử
├── notebooks/               Workflow M1, M2, M3
├── docs/                    Tài liệu milestone, pipeline và dataset
├── tests/                   Kiểm thử tự động
├── figures/                 Biểu đồ, sơ đồ gốc và poster
└── data/                    Dataset và checkpoint local, Git bỏ qua
```

M2 xuất `elements.jsonl`, `hierarchy.jsonl`, `bibtex.jsonl`, `metrics_m2.json`. M3 preparation xuất Parquet cho Train, Validation, Test và toàn bộ pairs. Dataset cuối trong báo cáo có sáu bảng `papers`, `references`, `elements`, `hierarchy`, `bibtex`, `predictions`. Không commit checkpoint, thông tin đăng nhập hoặc danh sách ID cục bộ.

Cài dependency ML rồi luôn gọi pytest qua interpreter (`python -m pytest`, không dùng `pytest` trần) để `src` import được:

```bash
python -m pip install -r requirements-m3-ml.txt
python -m pytest -q tests
```

Kiểm tra riêng:

```bash
python -m pytest -q tests/test_m3_matching.py      # chuẩn bị dữ liệu, labels, features, recovery
python -m pytest -q tests/test_m3_ml_contract.py   # pipeline ML end-to-end synthetic nhỏ
python -m pytest -q tests/test_m3_original_pipeline.py tests/test_official_mrr.py  # Pipeline 1 và MRR@5 contract
```

`test_m3_ml_contract.py` tạo snapshot năm Range nhỏ tại chỗ và chạy prepare, split, streaming export, model-lock, audit, dry-run mà không fit model đầy đủ hay chấm Test thật.

## Thành viên và dataset

| Member | Student ID | Hugging Face dataset |
| --- | --- | --- |
| Bùi Minh Đức | 21127596 | [MinDuc2412/21127596](https://huggingface.co/datasets/MinDuc2412/21127596) |
| Võ Tấn An | 24127318 | [torusama/24127318-group-6](https://huggingface.co/datasets/torusama/24127318-group-6) |
| Nguyễn Phạm Tuấn Đạt | 24127342 | [juanedas/24127342](https://huggingface.co/datasets/juanedas/24127342) |
| Huỳnh Đức Dương | 24127348 | [Duong-Huynh/24127348](https://huggingface.co/datasets/Duong-Huynh/24127348) |
| Trần Quốc Hiếu | 24127372 | [tranquochieu131006/24127372](https://huggingface.co/datasets/tranquochieu131006/24127372) |

Dự án môn Nhập môn Khoa học dữ liệu, Nhóm 06, Khoa Công nghệ Thông tin, Trường Đại học Khoa học Tự nhiên, ĐHQG-HCM.
