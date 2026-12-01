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
| M3 — Người 1: Data Preparation | `src/m3_matching/`: Cleaning, Manual/Automatic Labeling, Feature Engineering (14 features), Candidate Pair Dataset và publication-level split | [README chung M3](src/m3_matching/README.md) |
| M3 — Người 2: Machine Learning & Evaluation | `scripts/m3_global5_v2/`: tiếp nhận cặp/nhãn, chọn 13 features loại `doi_match`, LR13/LightGBM13, baselines B1/B2, MRR@5, Top-5 và Predictions | [README kỹ thuật ML Global5 V2](docs/m3_global5_v2/README.md) |
| Utils / schema | `src/common/`: ID, I/O, schema phẳng và đo tài nguyên | [README chung](src/common/README.md) |
| Hugging Face | Thành viên xuất bản tích hợp năm bảng M1/M2 với `predictions` của ML | [Checklist + dataset card](docs/huggingface/README.md) |

Luồng đọc: README này tổng quan M1–M3 → [README chung Milestone 3](src/m3_matching/README.md)
trình bày đầy đủ Data Preparation và Machine Learning & Evaluation →
[README kỹ thuật Global5 V2](docs/m3_global5_v2/README.md) giải thích chi tiết phần ML.

Phần ML dùng các feature/nhãn do upstream bàn giao, không nhận là tác giả
Cleaning, Labeling hoặc Feature Engineering. Không đưa references thiếu
arXiv ID vào pool M3. Công trình đúng nằm ngoài pool vẫn có thể không ghép được.

Quy trình M3 hiện hành:
`Cleaning → Labeling → 14 Features → Chọn 13 Features → Train LR13/LightGBM13 → Validation → Test → Top-5 Predictions`.
LR13 là mô hình chính, LightGBM13 là đối chứng phi tuyến; cả hai đã được huấn
luyện trên Train và đánh giá trên Validation/Test. B1/B2 là baselines không
cần huấn luyện. [Runner Global5 V2](M3_GLOBAL5_V2_RUN.ps1) vận hành phần ML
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
.\.venv\Scripts\python.exe -m pip install -r requirements-m3-global5.txt
# Để khớp môi trường kiểm thử hiện tại trên Python 3.13:
# .\.venv\Scripts\python.exe -m pip install -r requirements-m3-global5-v2-tested.txt
```

Nếu làm cả M1/M2 và phần chuẩn bị dữ liệu M3:

```powershell
.\.venv\Scripts\python.exe -m pip install -r src/requirements.txt -r requirements-m3-global5.txt
```

ML cần NumPy, pandas, PyArrow, scikit-learn, joblib và LightGBM 4.7.0;
pytest phục vụ kiểm thử. Runner tự ưu tiên `.venv\Scripts\python.exe`, không
bắt buộc activate. Nếu máy chặn `.ps1`, có thể dùng `powershell.exe -NoProfile
-ExecutionPolicy Bypass -File ...` cho riêng tiến trình chạy, không đổi policy
của hệ thống. Không commit API keys, dữ liệu, model `.joblib` hoặc `outputs/`.

## Cấu trúc và input

```text
src/{common,m1_crawling,m2_parsing,m3_matching}/  # phần của các thành viên
scripts/m3_global5_v2/                         # Prepare, Train/Valid, Handoff V2
scripts/m3_global5/                            # implementation Test/Export dùng trainer V2
configs/m3_global5_v2/                         # CSV split + manifest SHA256 bất biến
docs/m3_global5_v2/                            # hướng dẫn ML hiện tại
docs/history/                                 # giải thích hai JSON bằng chứng V1 tối thiểu
docs/huggingface/                              # card template, chưa phải dataset đã publish
results/m3_global5_v2/                         # JSON kết quả đã khóa, bản sao nguyên byte
data/m3/global5_input_v2/range_1/dataset_pairs.parquet
data/m3/global5_input_v2/range_2/dataset_pairs.parquet
data/m3/global5_input_v2/range_3/dataset_pairs.parquet
data/m3/global5_input_v2/range_4/dataset_pairs.parquet
data/m3/global5_input_v2/range_5/dataset_pairs.parquet
outputs/                                      # local-only, không có trong Git
```

M1/M2 tạo `papers`, `references`, `elements`, `hierarchy`, `bibtex`;
thành viên M3 dữ liệu tạo nhãn và pair features. Input ML là **năm file đầy đủ
`dataset_pairs.parquet`**, không dùng năm `train_pairs.parquet` của các split cũ.
Link nguồn, kích thước và SHA256 nằm trong
[manifest V2](configs/m3_global5_v2/global5_split_manifest_v2.json).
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
   .\M3_GLOBAL5_V2_RUN.ps1 -Phase check
   .\M3_GLOBAL5_V2_RUN.ps1 -Phase all -RunId v2_repro_01 -DryRun
   # Những lệnh sau thực sự tạo dữ liệu/train/evaluate; chỉ chạy khi cần tái lập:
   .\M3_GLOBAL5_V2_RUN.ps1 -Phase prepare -RunId v2_repro_01
   .\M3_GLOBAL5_V2_RUN.ps1 -Phase train   -RunId v2_repro_01
   .\M3_GLOBAL5_V2_RUN.ps1 -Phase test    -RunId v2_repro_01
   .\M3_GLOBAL5_V2_RUN.ps1 -Phase export  -RunId v2_repro_01
   .\M3_GLOBAL5_V2_RUN.ps1 -Phase audit   -RunId v2_repro_01
   ```

`train` gồm cả Validation và B1/B2 comparison; `test` kiểm model lock trước
khi đánh giá. `all` tương đương năm phase cuối, **không chạy freeze**, và từ chối
nếu bất kỳ output tương ứng đã tồn tại. Mặc định không truyền phase chỉ chạy
`check`, không train. Config V2 đã có trong Git; generator và phase `freeze`
đã được xóa. Tái lập bằng Prepare từ năm input đúng hash và split đã khóa.
Xem README ML để gọi trực tiếp từng Python module.

**Không dùng `src.m3_matching.run_m3` làm entrypoint ML:** module đó và exporter
Hugging Face tổng thể vẫn có stub. Hướng dẫn cũ trong tài liệu thành viên không
thay cho runner Global5 V2 này.

## Kết quả đã khóa và giới hạn

Đọc từ [JSON V2](results/m3_global5_v2/), không train/tính lại Test khi viết README:

| Hạng mục | Kết quả |
| --- | --- |
| Training | 23.392.306 pairs, 795.423 queries |
| Predictions | 795.725 queries trên Train/Valid/Test |
| Validation, 248 queries | B1 0.582661; B2 0.585685; LR13 **0.588710**; LightGBM13 0.586694 |
| Test, LR13 chính | **MRR@5 0.833333**, 54 queries |
| Handoff audit | PASS; schema 9 cột, hash và query counts đã được kiểm |

LR13 đạt MRR@5 cao nhất trên Validation (**0.588710**). Theo
[Test JSON V2](results/m3_global5_v2/global5_test_metrics.json), B1, B2, LR13
và LightGBM13 đều đạt **0.833333** trên Test; vì vậy chưa có bằng chứng LR13
vượt baseline trên Test.

LR13 được chọn trước Test. GT null có RR=0 theo metric đang dùng; đây không
phải accuracy hoặc mô hình abstention. Nhãn tự động có thể dựa vào DOI/title/
author/year; bỏ feature `doi_match` không tự loại hết bias của nhãn.

**Giới hạn bắt buộc công khai:** 120 Train publications chưa xác minh provenance
nguồn nhãn với map trước; Test publications đã từng xuất hiện trong V1 lịch sử,
nên V2 không phải blind Test hoàn toàn mới. Statement nhân số publication
manual/auto holdout theo số thành viên `k`; split Global5 này giữ 1 manual +
1 auto mỗi holdout, tương ứng `k=1`. Nhóm phải xác nhận phạm vi chấm `k` trước
nộp, không tự đổi split đã khóa trong đợt chuẩn hóa này.

## Kiểm thử và bàn giao

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_m3_global5_contract.py tests/test_m3_global5_v2_contract.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m scripts.m3_global5_v2.M3_GLOBAL5_PREPARE_V2 --help
```

Tests dùng dữ liệu giả lập cho hashing, split, labels, stable ranking, Top-5 và
schema; không fit model đầy đủ hoặc tính lại Test thật. `check` kiểm cả năm
SHA256 **trước khi Prepare tạo output**. Byte CSV split được bảo toàn qua Git
bằng `.gitattributes`, kể cả trên Linux.

Đầu ra bàn giao chính là `outputs/global5_predictions_<RunId>/predictions.parquet`
cùng manifests/model lock và kết quả audit; xem [schema và tái lập](docs/m3_global5_v2/README.md).
[MERGE_READINESS.md](MERGE_READINESS.md) ghi KEEP/ARCHIVE/DELETE, tests và việc
phối hợp Hugging Face. Nhánh này **chưa merge vào main**, chưa tuyên bố dataset
đã publish. Scripts thí nghiệm Range1/V1 đã xóa khỏi nhánh hiện tại; Git vẫn
lưu lịch sử. [Bằng chứng V1 tối thiểu](docs/history/README.md) giải thích việc
Test đã từng được xem, không dùng thay kết quả V2.
