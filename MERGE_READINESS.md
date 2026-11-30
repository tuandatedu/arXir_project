# M3-model — trạng thái chuẩn bị review trước merge

Ngày kiểm tra: **30/11/2026**, Windows PowerShell, Python3.13.16.
Phạm vi: Machine Learning & Evaluation Global5 V2. **Chưa merge, chưa rebase,
chưa push và không sửa main.** Source ML đủ để review; việc công bố tuân thủ
toàn nhóm và xuất bản Hugging Face còn các điều kiện ở mục 7.

## 1. Hiện trạng và giới hạn thay đổi

Đầu phiên, `M3-model` sạch tại `d9929a83e76a3cc7eb9cd19be396735e45c8bc7d`.
Đã fetch để so sánh với `origin/main` tại
`9ec8f7860578d9b9799add02141552b9ec2fb238`; merge-base là
`41bf312148a9eefdc61372b4526859fc38cae4c6`.
Không checkout hoặc chỉnh sửa main; không có local branch tên main.
Commit chuẩn hóa được tạo trên M3-model sau khi hoàn tất kiểm tra; SHA báo ở
kết quả bàn giao, tránh ghi SHA tự tham chiếu trong chính commit.

Không sửa `src/` gồm M1, M2, Cleaning, Labeling, Features và các module chung.
Không đổi nhãn, candidate pool, 13 features/thứ tự, parameters, split membership
hoặc artifact đã khóa. Không train full, không chạy phase Test thật, không
tính lại Test MRR. Chỉ đọc Test JSON lịch sử để mô tả số liệu được bàn giao.

## 2. KEEP / ARCHIVE / DELETE

[FILE_CLASSIFICATION.csv](docs/m3_global5_v2/FILE_CLASSIFICATION.csv) liệt kê
từng file được theo dõi và file mới trong phạm vi commit, kèm lý do.
`data/`, `outputs/`, `.venv/` là local-only, không thuộc inventory source Git.
Tổng cộng 139 files: **117 KEEP, 22 ARCHIVE, 0 DELETE**.

| Phân loại | Files / quyết định |
| --- | --- |
| KEEP | Toàn bộ code/tài liệu của các thành viên trong `src/`, M1 notebooks và tests cũ; không chỉnh sửa. |
| KEEP | V2 Prepare/Train/Validate/configs; runner theo phase; canonical handoff trong `scripts/m3_global5_v2/`. |
| KEEP | `scripts/m3_global5/M3_GLOBAL5_TEST_AND_EXPORT.py` và `M3_GLOBAL5_TRAIN_VALIDATE.py`: shared Test/Export còn import FEATURES/evaluate_models từ namespace V1. |
| KEEP | Root handoff là wrapper CLI tương thích; root guide trỏ tới README canonical; README/dependencies/tests/checklist HF mới. |
| KEEP | Năm JSON nhỏ dưới `results/m3_global5_v2/` là bản sao nguyên byte từ outputs đã khóa, không phải kết quả chạy lại. |
| ARCHIVE, giữ đường dẫn | Sáu script Range1, hai predictions audits cũ, freeze generator/inventory, V1 configs/results/prepare và README V1. Giữ nguyên source/artifacts vì còn CLI/template/imports hoặc bằng chứng lịch sử. |
| ARCHIVE, bản sao riêng | Guide V2 ban đầu lưu nguyên byte tại `docs/history/M3_GLOBAL5_V2_HUONG_DAN_HOAN_THANH_2026-11-29.md`; nội dung “chưa thực thi” là trạng thái lúc viết. |
| DELETE | **0 file** bị xóa vĩnh viễn; chưa có bằng chứng đủ chắc để xóa các tham chiếu lịch sử. |

[Chỉ mục lịch sử](docs/history/README.md) giải thích vì sao không di chuyển cơ
học toàn bộ namespace V1. Không phục hồi ZIP, datasets hoặc outputs lớn đã
được dọn trong commit cũ.

## 3. Thay đổi và lý do

| File / hàm | Thay đổi và tác dụng |
| --- | --- |
| `M3_GLOBAL5_V2_RUN.ps1` | Mặc định `check`; `all` chỉ Prepare → Train/Valid → Test → Export → Audit, không freeze. Kiểm cả năm thư mục output trước khi thực thi; mỗi phase từ chối ghi đè. Thêm RunId, PythonExe, AuditReportDir và DryRun. |
| `scripts/m3_global5_v2/M3_GLOBAL5_PREPARE_V2.py::validate_sources` | Kiểm đầy đủ size và SHA256 của cả năm nguồn trước import Arrow/tạo output. Thêm check-only; kiểm lại hash sau khi đọc mỗi nguồn. Không đổi selection features, labels hoặc split. |
| `.gitattributes` và split CSV V2 trong Git | Trước sửa, blob Git normalize CRLF thành LF nên không khớp hash đã khóa của file local. Đặt `-text` và stage lại đúng bytes có sẵn; không sửa nội dung hay checksum local. Bảo toàn bytes của JSON evidence và guide archive qua checkout. |
| Handoff canonical + wrapper root | Giữ nguyên implementation audit; wrapper chuyển tới module canonical. Chỉ hash/schema/query/provenance, không fit hoặc tính MRR. CLI cũ tiếp tục hoạt động. |
| README root/V2 và guide | Đường chạy thực tế, phân công, lý thuyết ML đang dùng, outputs, results/caveats. Gỡ hướng dẫn chạy stub `run_m3` như entrypoint hoàn thiện. |
| Dependencies | Cho phép pandas>=2,<4 để bao gồm môi trường thực tế pandas3.1.1; thêm file pin đúng môi trường kiểm thử. Không thay dependencies upstream trong `src/requirements.txt`. |
| Tests V2 | Bổ sung fixtures nhỏ và contract tests cho preflight, không ghi đè, bảo toàn labels/features, stable ranking/schema, model lock, CLI và PowerShell. |
| `results/m3_global5_v2/` | Lưu portable evidence để các link README có nội dung khi clone; paths tuyệt đối bên trong JSON vẫn là provenance của run cũ. |

SHA256 split CSV V2 phải giữ:
`95daea87143e14fd3d7011abf82fa9d144e4ad31c6d596741f4a4fd68905ef51`.
Đổi representation của blob Git để khớp manifest không phải chọn split mới.
Không sửa trainer V2 hoặc shared Test/Export; parameters và cách tính MRR
vẫn là implementation tạo artifact đã khóa.

## 4. README và đối chiếu statement

Nguồn yêu cầu: [statement matching chính thức](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/).

| Yêu cầu | Tài liệu / trạng thái |
| --- | --- |
| Tổng quan M1–M3, setup, dependencies, cấu trúc, lệnh thật và outputs | [README root](README.md); link tới tài liệu chủ M1/M2/M3 dữ liệu, không nhận là phần ML. |
| Model, features, binary classification → ranking, batching/memmap/scaler | [README ML V2](docs/m3_global5_v2/README.md); liệt kê đúng 13 features, loại DOI và các giới hạn bộ nhớ. |
| B1/B2, LR13 primary, LightGBM đối chứng, stable Top-5 và MRR@5 | README ML, source và synthetic contract tests; GT null RR=0. |
| Publication split, pre-Test locking và tái lập | CSV/manifest đã khóa; check-only SHA, runner theo phase và fresh RunId; không đổi holdouts. |
| Predictions phẳng 9 cột, Top-5, partition/query membership | Handoff audit PASS trên snapshot local; không sửa năm bảng của chủ M1/M2. |
| Dataset card sáu configs, không custom loader | [HF checklist](docs/huggingface/README.md) và [template YAML](docs/huggingface/README_TEMPLATE.md) đã có; cần chủ xuất bản tích hợp/kiểm viewer. Chưa publish. |
| Số lượng manual/auto, quota holdout theo k, provenance của toàn nhóm | **Cần phối hợp**, không tuyên bố đã audit lại toàn bộ nhãn hoặc đủ quota. Xem mục 7. |

## 5. Kiểm thử đã thực thi

### Unit / contract / imports

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests/test_m3_matching.py tests/test_m3_doi.py tests/test_m3_global5_contract.py tests/test_m3_global5_v2_contract.py -q -p no:cacheprovider
```

Kết quả thực tế: **58 passed in 4.76s**, không skipped/failed. Bao gồm:

- R5 bị sửa nhưng giữ nguyên kích thước hoặc thiếu SHA: bị chặn trước tạo output.
- Check-only giữ nguyên thư mục có sẵn; Prepare dùng fixture năm ranges/batch1,
  bảo toàn GT/labels/13 features/partitions và từ chối output đã tồn tại.
- Export dùng dummy classifier qua batch boundary, stable ties, Top-5/schema
  và null padding; model lock sai bị chặn trước deserialize.
- Năm CLI `--help` import thực tế, gồm cả handoff wrapper và canonical module.
- PowerShell `all -DryRun` có đúng năm bước, không freeze; kiểm từng trường hợp
  output Prepare/Models/Test/Predictions/Audit đã tồn tại và không gọi Python.

Tests dùng dữ liệu giả lập, đọc JSON evidence để đối chiếu, không score lại
Test thật. Syntax toàn bộ Python source được kiểm bằng AST, không tạo bytecode;
PowerShell parser và Markdown links được kiểm riêng trước commit.

### Snapshot thật, chỉ đọc

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\M3_GLOBAL5_V2_RUN.ps1 -Phase check
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\M3_GLOBAL5_V2_RUN.ps1 -Phase audit -RunId v2_01 -AuditReportDir .\outputs\global5_handoff_audit_v2_review_20261130
git diff --check
```

| Kiểm tra | Kết quả |
| --- | --- |
| `check` trên năm nguồn thật | PASS: đủ năm SHA256 khớp manifest, không ghi output. |
| Handoff canonical trên artifact cũ | PASS: 795.725 rows, 18.642 publications, schema, queries, partition, hashes/provenance. Chỉ tạo report ở thư mục audit mới. |
| 104 files được chụp SHA trước sửa | PASS: code `src/`, configs/results cũ, năm raw inputs và toàn bộ frozen output/model/predictions/manifests không đổi bytes. |
| Năm JSON evidence + guide archive | PASS: bằng byte/hash với bản gốc lúc chụp. |
| Python syntax | PASS: AST parse 86 files Python trong inventory. |
| PowerShell syntax | PASS: `System.Management.Automation.Language.Parser::ParseFile`, không có parse errors. |
| Markdown links | PASS: 39 liên kết local trong README/guide/checklist/report mới đều tồn tại. |
| HF card | Đủ 6 configs/đường dẫn đúng cấu trúc; venv không có PyYAML nên chưa chạy YAML parser hoặc Hub viewer. Chủ xuất bản phải kiểm sau tích hợp. |
| Bảo toàn whitespace evidence | `.gitattributes` nhận diện CRLF của CSV/JSON và giữ trailing space có sẵn của đúng một guide archive. Không tắt whitespace checks cho code/tài liệu mới. |
| `git diff --check` | PASS; kiểm lại cả staged diff trước commit. |

Không đưa `data/`, `outputs/`, Parquet hoặc joblib vào commit. Môi trường kiểm
thử được pin trong `requirements-m3-global5-v2-tested.txt`; đây không phải xác
nhận môi trường của mọi run huấn luyện lịch sử.
Evidence kiểm tra trước/sau trên máy này nằm tại
`C:\1_HDD\IntroDS_M3\standardize_m3_global5_v2_20261130\`.

## 6. Kết quả được bảo toàn

Nguồn: [JSON evidence V2](results/m3_global5_v2/).

| Hạng mục | Kết quả đã khóa, không chạy lại |
| --- | ---: |
| Train pairs | 23.392.306 |
| Predictions | 795.725 |
| Validation B1 MRR@5 | 0.582661 |
| Validation B2 MRR@5 | 0.585685 |
| Validation LR13 MRR@5 | 0.588710 |
| Validation LightGBM13 MRR@5 | 0.586694 |
| Test LR13 MRR@5, 54 queries | 0.833333 |

Không suy Test metrics của model khác. Predictions SHA256 vẫn là
`3d4cec3ea72751a91d69e011e011ece4f5afa9cba74373946b018d7152910cbb`.
Một known GT ngoài pool được giữ nguyên, không đổi nhãn để làm audit đẹp hơn.

## 7. Chức năng còn thiếu và việc phải phối hợp

1. **Chủ M3 dữ liệu:** xác minh provenance nguồn nhãn của 120 Train publications
   so với map trước. Chưa có kết luận tự động rằng các nhãn này sai; không đổi
   GT trong đợt chuẩn hóa. Automatic GT có thể dựa DOI/title/author/year;
   bỏ `doi_match` không chứng minh đã hết label bias.
2. **Nhóm/giảng viên:** xác nhận quota theo số thành viên `k`. V2 giữ 1 manual +
   1 auto ở mỗi Valid/Test, tương ứng k=1. Chưa đủ căn cứ tuyên bố đạt quota cho
   mọi quy mô nhóm hoặc toàn bộ số lượng manual/auto trong statement. Không
   tự đổi split đã khóa; nếu cần thiết kế khác, phải là protocol mới được duyệt.
3. **Người viết báo cáo:** công khai Test publications đã được xem trong V1.
   V2 không phải blind Test mới; không dùng kết quả Test để chọn lại model.
4. **Chủ Hugging Face:** nhận predictions có hash nêu trên và manifests/audit;
   tích hợp với năm bảng M1/M2. Xác nhận schemas, row counts, IDs liên bảng,
   sharding/checksum/license và quota. Điền template, upload rồi thử đủ sáu
   configs/viewer/streaming trên URL thật, cung cấp URL/version và nguồn commit.
   Đây chưa phải công việc đã thực hiện trong nhánh ML.
5. **Owner pipeline tích hợp:** `src/m3_matching/run_m3.py` và exporter HF tổng
   thể còn stub; không nằm trong phạm vi triển khai này. ML có CLI độc lập đầy
   đủ, không cần stub để chạy snapshot. Chủ dữ liệu cập nhật tài liệu riêng khi
   họ hoàn thiện entrypoint; root README đã cảnh báo hướng dẫn legacy.

## 8. Nguy cơ conflict và bước review

Trước chuẩn hóa, không có đường dẫn thay đổi chồng nhau giữa nhánh và main.
Sau khi hoàn thiện README, so sánh từ merge-base cho thấy **1 đường dẫn chồng
nhau: `README.md`**, cần reviewer đối chiếu nội dung của hai bên khi merge. Đây là
kiểm tra read-only theo đường dẫn, **không phải chạy thử merge** và không bảo
đảm tích hợp ngữ nghĩa thành công. Main có thay đổi M1/M2 của thành viên khác;
reviewer cần giữ chúng, kiểm lại README/requirements/imports sau tích hợp.
README main đã thêm links `docs/m1/`, `notebooks/`, M2 notebook/Rev14 và cài đặt
riêng của M2; các paths đó chưa thuộc snapshot nhánh này. Khi giải quyết README,
giữ hướng dẫn upstream và nối thêm workflow ML V2, không thay toàn bộ bằng một bên.

Chỉ kết luận với origin/main SHA đã ghi ở mục1; nếu main tiến thêm phải kiểm
lại. Snapshot/input SHA cố định có thể từ chối dữ liệu upstream mới, đúng thiết
kế; không sửa hash hay ghi đè để ép chạy. Các vấn đề quota/provenance/HF ở trên
cần được người phụ trách xác nhận trước tuyên bố hoàn thành nộp bài toàn nhóm.

Nhánh được commit local sau kiểm tra; không merge, rebase, force-push hoặc
thay đổi main trong nhiệm vụ này. Người dùng/reviewer quyết định thời điểm push
và merge ở bước tiếp theo.
