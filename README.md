<<<<<<< HEAD
# arXiv Project — HCMUS Intro-DS

Project xử lý dữ liệu bài báo arXiv qua ba milestone: thu thập dữ liệu (M1), chuẩn hóa LaTeX và tài liệu tham khảo (M2), sau đó chuẩn bị dữ liệu matching (M3). Yêu cầu môn học được mô tả trong [lab book](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/).

| Phần | Công việc | Hướng dẫn |
| --- | --- | --- |
| M1 | Thu thập metadata, source LaTeX và references từ Semantic Scholar | [README M1](src/m1_crawling/README.md) · [tài liệu bổ sung](docs/m1/README.md) |
| M2 | Đọc source M1, chuẩn hóa nội dung, cấu trúc và bibliography | [README M2](src/m2_parsing/README.md) |
| M3 | Làm sạch, gán nhãn, tạo đặc trưng và dữ liệu cho matching | [README M3](src/m3_matching/README.md) · [hướng dẫn matching](src/m3_matching/MATCHING_M3.md) |

Notebook được chia theo milestone trong [notebooks/](notebooks/README.md). Các module Python nằm trong `src/`, kiểm thử trong `tests/`, cấu hình và schema dùng chung trong `src/common/`.

## Cài đặt

Python 3.10 trở lên. Từ thư mục gốc project:

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r src/requirements.txt
```

Nếu chỉ chạy M2, có thể cài `python -m pip install -r src/m2_parsing/requirements.txt`. Key Semantic Scholar có thể đặt trong biến môi trường `S2_API_KEY` khi chạy M1. Không đưa key, `assigned_ids.txt` hay dữ liệu chạy vào Git.

## Cách chạy

**M1:** xem [hướng dẫn M1](src/m1_crawling/README.md) và [notebook M1](notebooks/m1/M1.ipynb). Các notebook khác cho crawler và Semantic Scholar được liệt kê trong mục lục notebook. Với danh sách ID cục bộ, CLI nhận file UTF-8 có một arXiv ID mỗi dòng:

```bash
python -m src.m1_crawling.run_m1 --ids assigned_ids.txt
```

**M2:** [notebook M2](notebooks/m2/M2.ipynb) tự tải code M2 từ GitHub vào Colab. Đổi `RANGES` rồi chạy các cell; tài khoản Google cần có quyền đọc checkpoint M1 của các range đã chọn. Bài hoặc phiên bản không có LaTeX được ghi nhận là empty và bỏ qua phần chuẩn hóa. Xem [README M2](src/m2_parsing/README.md) để chạy local, tiếp tục batch và đọc kết quả. Code hiện tại dùng pipeline revision 14; kết quả Rev13/FIX143 cũ được lưu riêng.

**M3:** notebook [M3_matching.ipynb](notebooks/m3/M3_matching.ipynb) và [hướng dẫn matching](src/m3_matching/MATCHING_M3.md) mô tả các bước làm sạch, gán nhãn, tạo đặc trưng và bộ dữ liệu. Các bước model, đánh giá và xuất dữ liệu vẫn còn phần chưa triển khai; `run_m3.py` chưa phải CLI hoàn chỉnh.

## Dữ liệu và đầu ra

M1 sử dụng working corpus và checkpoint theo batch. M2 tạo `elements.jsonl`, `hierarchy.jsonl`, `bibtex.jsonl` và `metrics_m2.json`; khi chạy qua notebook, mỗi range có ZIP bảng và các báo cáo kiểm tra riêng. M3 sử dụng dữ liệu M1/M2 cùng nhãn manual và automatic. Xem hướng dẫn từng milestone để biết layout cụ thể.

`data/` là thư mục dữ liệu local và được Git bỏ qua. Không commit checkpoint, kết quả chạy hoặc thông tin đăng nhập vào repo.

## Kiểm thử

```bash
python -m pip install pytest
python -m pytest -q tests
```

Có thể chạy riêng kiểm thử M2 bằng `python -m pytest -q tests/test_m2_*.py` trên shell hỗ trợ mở rộng wildcard, hoặc chọn các file kiểm thử cụ thể. Kiểm thử không thay thế việc rà soát kết quả khi chạy trên dữ liệu thật.
=======
# arXiv Project — BibTeX–Reference Matching

Dự án Intro to Data Science gồm ba milestone: thu thập tài liệu arXiv và
references (M1), phân tích LaTeX/BibTeX (M2), rồi ghép từng BibTeX entry với
reference có arXiv ID trong cùng publication (M3).

[Statement M3 chính thức](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/)
quy định Top-5, MRR@5 và sáu bảng Parquet của dataset cuối cùng.

## Phân công và tài liệu

| Phần | Code / trách nhiệm | Tài liệu |
| --- | --- | --- |
| M1 | `src/m1_crawling/`: metadata, mọi version `.tex/.bib`, references Semantic Scholar | [README M1](src/m1_crawling/README.md) |
| M2 | `src/m2_parsing/`: đường biên dịch, hierarchy, cleanup, BibTeX và dedup | [README M2](src/m2_parsing/README.md) |
| M3 | `src/m3_matching/`: dữ liệu cặp, huấn luyện, đánh giá và Top-5 | [README M3](src/m3_matching/README.md) |
| Utils / schema | `src/common/`: ID, I/O, schema phẳng và đo tài nguyên | [README chung](src/common/README.md) |
| Hugging Face | Thành viên xuất bản tích hợp năm bảng M1/M2 với `predictions` của ML | [Checklist + dataset card](docs/huggingface/README.md) |

Luồng đọc: README này tổng quan M1–M3 → README Milestone 3 trong bảng trên,
trình bày đầy đủ Data Preparation và Machine Learning & Evaluation → tài liệu
kỹ thuật M3 Machine Learning & Evaluation được liên kết từ README Milestone 3 khi cần chi tiết ML.

Phần ML dùng các feature/nhãn do upstream bàn giao, không nhận là tác giả
Cleaning, Labeling hoặc Feature Engineering. Không đưa references thiếu
arXiv ID vào pool M3. Công trình đúng nằm ngoài pool vẫn có thể không ghép được.

Quy trình M3 hiện hành:
`Cleaning → Labeling → 14 Features → Chọn 13 Features → Train LR13/LightGBM13 → Validation → Test → Top-5 Predictions`.
LR13 là mô hình chính, LightGBM13 là đối chứng phi tuyến; cả hai đã được huấn
luyện trên Train và đánh giá trên Validation/Test. B1/B2 là baselines không
cần huấn luyện. [Runner M3 Machine Learning & Evaluation](run_m3_ml.ps1) vận hành phần ML
từ Prepare theo split đã khóa đến đánh giá và xuất predictions bằng LR13.

## Môi trường

Code ML dùng Python **3.11+**; môi trường kiểm thử ngày 30/11/2026 là
**CPython 3.13.16 / Windows x64**. Dùng đúng phiên bản thư viện khi nạp model
đã lưu. File pin dưới đây ghi môi trường kiểm thử hiện tại, không khẳng định
mọi run lịch sử đều được huấn luyện với cùng toàn bộ phiên bản đó.

```powershell
cd C:\1_HDD\IntroDS_M3\arXir_project_ML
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

## Chạy thực tế theo thứ tự

1. Thành viên M1 chạy workflow arXiv/S2 trong README M1, bàn giao source và bảng
   metadata. `run_arxiv_only --help` là CLI crawler thực có; không đồng nhất
   crawler arXiv với việc đã chạy cả Semantic Scholar.
2. Thành viên M2 đặt checkpoint/tables đúng cấu trúc và dùng CLI thật:

   ```powershell
   .\.venv\Scripts\python.exe -m src.m2_parsing.run_m2 --init-layout
   .\.venv\Scripts\python.exe -m src.m2_parsing.run_m2 --ranges all --workers 2 --resume --require-references
   ```

3. Thành viên M3 dữ liệu chuẩn bị nhãn/14 features theo tài liệu của họ;
   ML tiếp nhận năm pair datasets đã khóa, giữ nguyên GT và pool.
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

## Kết quả chính thức đã khóa và giới hạn

Đọc từ [bằng chứng chính thức](submission/m3_ml/), không train/tính lại Test khi viết README:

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

LR13 được chọn trước Test. GT null có RR=0 theo metric đang dùng; đây không
phải accuracy hoặc mô hình abstention. Nhãn tự động có thể dựa vào DOI/title/
author/year; bỏ feature `doi_match` không tự loại hết bias của nhãn.

**Giới hạn bắt buộc công khai:** 120 Train publications chưa xác minh provenance
nguồn nhãn với map trước; Test publications đã từng xuất hiện trong V1 lịch sử,
nên Test không phải blind holdout hoàn toàn mới. Statement nhân số publication
manual/auto holdout theo số thành viên `k`; split này giữ 1 manual +
1 auto mỗi holdout, tương ứng `k=1`. Nhóm phải xác nhận phạm vi chấm `k` trước
nộp, không tự đổi split đã khóa trong đợt chuẩn hóa này.

## Kiểm thử và bàn giao

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_m3_ml_metrics.py tests/test_m3_ml_contract.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m src.m3_matching.ml.prepare --help
```

Tests dùng dữ liệu giả lập cho hashing, split, labels, stable ranking, Top-5 và
schema; không fit model đầy đủ hoặc tính lại Test thật. `check` kiểm cả năm
SHA256 **trước khi Prepare tạo output**. Byte CSV split được bảo toàn qua Git
bằng `.gitattributes`, kể cả trên Linux.

Đầu ra bàn giao chính là `submission/m3_ml/predictions.parquet`, cùng evidence
đã khóa. Outputs tại `outputs/m3_ml/<RunId>/` chỉ dành cho tái lập; không thay
thế bộ kết quả chính thức. Schema và cách tái lập được trình bày trong README
Milestone 3 ở bảng phân công trên.
[MERGE_READINESS.md](MERGE_READINESS.md) ghi KEEP/ARCHIVE/DELETE, tests và việc
phối hợp Hugging Face. Nhánh này **chưa merge vào main**, chưa tuyên bố dataset
đã publish. Thử nghiệm nghiên cứu được lưu ZIP ngoài repository;
[provenance](submission/m3_ml/provenance.json) công khai việc Test đã từng được
xem. Bộ bàn giao hiện tại nằm trong `submission/m3_ml/`, không gồm các ZIP cũ.
>>>>>>> c8a19da6f920887b975dec79c52fea0f0aed55a9
