"""
Unit tests dành riêng cho phần việc của Người 1 (Milestone 3).
Kiểm tra các nhiệm vụ 1 đến 6:
1. Làm sạch dữ liệu (cleaning.py)
2. Gán nhãn thủ công & quota (labelling.py & manual_tool.py)
3. Gán nhãn tự động heuristic (labelling.py)
4. Vector 14 đặc trưng (features.py)
5. Tạo bảng dữ liệu huấn luyện từ các cặp (dataset.py)
6. Phân chia tập train / valid / test (split.py)
"""

import csv
import pathlib

import pytest
import src.m3_matching.dataset as dataset_module
from src.common.io import read_json, read_jsonl, write_json, write_jsonl
from src.m3_matching.cleaning import (
    normalize_authors,
    normalize_doi,
    normalize_title,
    normalize_year,
    prepare_bibtex_record,
    prepare_reference_record,
)
from src.m3_matching.dataset import build_citation_context_map, build_paper_pairs
from src.m3_matching.features import (
    author_overlap,
    feature_names,
    pair_feature_vector,
    title_similarity,
    year_distance,
)
from src.m3_matching.labelling import (
    auto_match_one,
    auto_label_publication,
    count_match_rules,
    load_labels,
    match_rule_one,
    save_labels,
    validate_label_quota,
)
from src.m3_matching.manual_tool import export_manual_template, import_manual_csv
from src.m3_matching.weak_negative import create_weak_negative_bundle
from src.m3_matching.prepare_dataset import run_preparation_pipeline
from src.m3_matching.split import split_publications
from src.m3_matching.weak_negative import create_doi_ablation_variant, create_weak_negative_variants
from src.m3_matching.audit_snapshot import audit_prepared_snapshot


# ---------------------------------------------------------------------------
# 1. Test Làm sạch dữ liệu (cleaning.py)
# ---------------------------------------------------------------------------
def test_normalize_title():
    raw_tex = r"Attention Is All You Need: {\textbf{Transformer}} & Networks"
    cleaned = normalize_title(raw_tex)
    assert "attention is all you need" in cleaned
    assert "transformer" in cleaned
    assert "{" not in cleaned and "}" not in cleaned and "\\" not in cleaned


def test_normalize_authors():
    authors_bib = ["Vaswani, Ashish", "Noam Shazeer", "Niki Parmar et al."]
    norm = normalize_authors(authors_bib)
    assert len(norm) == 3
    assert norm[0] == "vaswani, a"
    assert norm[1] == "shazeer, n"
    assert norm[2] == "parmar, n"


def test_normalize_title_decodes_latex_accents_before_braces():
    # Trước đây {} bị thay bằng space nên "Schr\"{o}dinger" -> "schr o dinger".
    cleaned = normalize_title(r'Schr\"{o}dinger Equation: {\textbf{Quantum}} Mechanics')
    assert cleaned == "schrodinger equation quantum mechanics"
    assert "schr o dinger" not in cleaned


def test_normalize_authors_keeps_name_particles_consistent():
    comma_form = normalize_authors(["van der Berg, Jan"])[0]
    plain_form = normalize_authors(["Jan van der Berg"])[0]
    assert comma_form == plain_form == "van der berg, j"
    assert normalize_authors(["María de la Cruz"])[0] == "de la cruz, m"
    assert normalize_authors(["de la Cruz, María"])[0] == "de la cruz, m"


def test_normalize_year():
    assert normalize_year(2017) == 2017
    assert normalize_year("2017") == 2017
    assert normalize_year("2017-06-12") == 2017
    assert normalize_year("InvalidYear") is None
    assert normalize_year(1700) is None


def test_prepare_records():
    bib = {"arxiv_id": "2310.12345", "citation_key": "v17", "title": "Test Title", "year": "2020"}
    bib_clean = prepare_bibtex_record(bib)
    assert bib_clean["title_norm"] == "test title"
    assert bib_clean["year_norm"] == 2020
    # Đảm bảo không sửa đổi dict gốc
    assert "title_norm" not in bib

    ref = {"arxiv_id": "2310.12345", "ref_arxiv_id": "1706.03762", "ref_title": "Test Title", "ref_submission_date": "2020-01-01"}
    ref_clean = prepare_reference_record(ref)
    assert ref_clean["title_norm"] == "test title"
    assert ref_clean["year_norm"] == 2020


def test_normalize_title_strips_citation_tails():
    raw = (
        "Outcome Monitors: Recovery Affordances for Silent Tool Failures. "
        "arXiv preprint. https://arxiv.org/abs/2608.19303v1"
    )
    assert normalize_title(raw) == "outcome monitors recovery affordances for silent tool failures"


def test_normalize_title_keeps_math_content():
    assert normalize_title("Beyond Top-$k$ Skill Retrieval") == "beyond top k skill retrieval"
    assert normalize_title("Beyond Top-k Skill Retrieval") == "beyond top k skill retrieval"


def test_normalize_title_strips_html_tags():
    assert normalize_title("<i>Attention</i> Is All You Need") == "attention is all you need"


def test_normalize_authors_splits_newlines():
    assert normalize_authors("Vaswani, Ashish\nShazeer, Noam") == [
        "vaswani, a",
        "shazeer, n",
    ]


def test_prepare_reference_normalizes_arxiv_id():
    ref = {"ref_arxiv_id": "arXiv:1706.03762v5", "ref_title": "Attention"}
    assert prepare_reference_record(ref)["ref_arxiv_id_norm"] == "1706.03762"


def test_prepare_bibtex_accepts_alias_columns():
    bib = {
        "bib_title": "Top-$k$ Retrieval",
        "bib_authors": "Doe, Jane",
        "bib_year": "2024",
        "bib_doi": "https://doi.org/10.1/ABC",
    }
    clean = prepare_bibtex_record(bib)
    assert clean["title_norm"] == "top k retrieval"
    assert clean["authors_norm"] == ["doe, j"]
    assert clean["year_norm"] == 2024
    assert clean["doi_norm"] == "10.1/abc"


def test_normalize_doi():
    assert normalize_doi("https://doi.org/10.1145/ABC.") == "10.1145/abc"
    assert normalize_doi("http://dx.doi.org/10.1145/abc") == "10.1145/abc"
    assert normalize_doi("doi:10.1145/abc") == "10.1145/abc"
    assert normalize_doi("   ") is None
    assert normalize_doi(None) is None
    assert normalize_doi("HTTPS://DOI.ORG/10.1145/ABC?ref=123#section") == "10.1145/abc"
    assert normalize_doi("<https://dx.doi.org/10.1145/ABC?source=x>") == "10.1145/abc"


def test_normalize_year_avoids_ambiguous_metadata_years():
    from src.m3_matching.cleaning import normalize_year

    assert normalize_year("2024-03-17") == 2024
    assert normalize_year("Volume 2020, published 2022") is None
    assert normalize_year("published in 2022") == 2022


def test_reference_doi_from_external_ids():
    ref = {
        "ref_arxiv_id": "1706.03762",
        "ref_title": "Attention Is All You Need",
        "externalIds": {"DOI": "https://doi.org/10.1/XYZ"},
    }
    assert prepare_reference_record(ref)["doi_norm"] == "10.1/xyz"


# ---------------------------------------------------------------------------
# 2 & 3. Test Gán nhãn thủ công & Tự động (labelling.py)
# ---------------------------------------------------------------------------
def test_auto_match_one():
    bib = {"title": "Attention Is All You Need", "authors": ["Vaswani, Ashish"], "year": 2017, "doi": "10.1234/test"}
    refs = [
        {"ref_arxiv_id": "1706.03762", "ref_title": "Attention Is All You Need", "ref_authors": ["Ashish Vaswani"], "ref_submission_date": "2017-06-12", "doi": "10.1234/test"},
        {"ref_arxiv_id": "1801.00000", "ref_title": "Unrelated Work on Vision", "ref_authors": ["LeCun, Yann"], "ref_submission_date": "2018-01-01"},
    ]
    matched = auto_match_one(bib, refs)
    assert matched == "1706.03762"

    unmatched_bib = {"title": "Completely Unknown Paper Not In References"}
    assert auto_match_one(unmatched_bib, refs) is None


def test_auto_match_doi_with_prefix():
    bib = {"title": "Different Title", "doi": "https://doi.org/10.1/ABC"}
    refs = [{"ref_arxiv_id": "ref.9", "ref_title": "Another Title", "doi": "doi:10.1/abc"}]
    assert auto_match_one(bib, refs) == "ref.9"


@pytest.mark.parametrize(
    ("bib", "refs", "expected"),
    [
        (
            {"url": "https://arxiv.org/abs/2608.27422"},
            [{"ref_arxiv_id": "2608.27422", "ref_title": "Candidate metadata title"}],
            "2608.27422",
        ),
        (
            {"title": "Some citation (arXiv:2604.03394)"},
            [{"ref_arxiv_id": "2604.03394", "ref_title": "Different title"}],
            "2604.03394",
        ),
        (
            {"eprint": "2604.03394v2"},
            [{"externalIds": {"ArXiv": "2604.03394"}, "ref_title": "Candidate"}],
            "2604.03394",
        ),
    ],
)
def test_auto_match_uses_arxiv_ids_from_bib_and_reference_metadata(bib, refs, expected):
    assert auto_match_one(bib, refs) == expected


def test_auto_label_null_records_heuristic_no_match_and_reason():
    ambiguous = auto_label_publication(
        "paper.1",
        [{"citation_key": "k1", "title": "Same Candidate Title"}],
        [
            {"ref_arxiv_id": "ref.1", "ref_title": "Same Candidate Title"},
            {"ref_arxiv_id": "ref.2", "ref_title": "Same Candidate Title"},
        ],
    )[0]
    assert ambiguous["groundtruth_arxiv_id"] is None
    assert ambiguous["label_status"] == "auto_no_match"
    assert ambiguous["null_reason"] == "ambiguous_exact_title_candidates"

    no_candidates = auto_label_publication(
        "paper.2", [{"citation_key": "k1", "title": "Some title"}], []
    )[0]
    assert no_candidates["label_status"] == "auto_no_match"
    assert no_candidates["null_reason"] == "no_candidate_with_arxiv_id"


def test_validate_label_quota():
    # 5 manual papers, mỗi bài 20 entries = 100 entries
    labels = {}
    for i in range(1, 6):
        labels[f"manual_p{i}"] = [
            {"citation_key": f"k{j}", "groundtruth_arxiv_id": f"ref{j}", "source": "manual"}
            for j in range(20)
        ]
    # 2 bài auto
    for i in range(1, 3):
        labels[f"auto_p{i}"] = [
            {"citation_key": f"ak{j}", "groundtruth_arxiv_id": f"aref{j}", "source": "auto"}
            for j in range(10)
        ]

    # Kiểm tra đạt quota với k=1
    validate_label_quota(labels, n_publications_total=20, k=1)

    # Thiếu manual papers (< 5)
    with pytest.raises(ValueError, match="Thiếu manual publications"):
        bad_labels = {k: v for k, v in list(labels.items())[:4]}
        validate_label_quota(bad_labels, n_publications_total=20, k=1)


def test_validate_label_quota_counts_matches_not_no_match():
    # Mỗi bài 12 match + 8 no_match = 20 entry "đã kiểm tra" nhưng chỉ 12 match.
    labels = {}
    for i in range(1, 6):
        rows = [
            {"citation_key": f"m{j}", "groundtruth_arxiv_id": f"ref{j}", "label_status": "match", "source": "manual"}
            for j in range(12)
        ]
        rows += [
            {"citation_key": f"n{j}", "groundtruth_arxiv_id": None, "label_status": "no_match", "source": "manual"}
            for j in range(8)
        ]
        labels[f"manual_p{i}"] = rows
    for i in range(1, 3):
        labels[f"auto_p{i}"] = [
            {"citation_key": f"ak{j}", "groundtruth_arxiv_id": f"aref{j}", "label_status": "match", "source": "auto"}
            for j in range(10)
        ]
    with pytest.raises(ValueError, match="cặp match"):
        validate_label_quota(labels, n_publications_total=20, k=1)


def test_match_rule_names_and_counts(tmp_path):
    refs = [
        {
            "arxiv_id": "paper.1",
            "ref_arxiv_id": "ref.1",
            "ref_title": "A sufficiently long title",
            "doi": "10.1234/abc",
            "ref_authors": ["Smith, John"],
            "ref_submission_date": "2020-01-01",
        }
    ]

    assert match_rule_one(
        {"citation_key": "k1", "doi": "10.1234/abc", "title": "Whatever"}, refs
    ) == ("ref.1", "exact_doi")
    assert match_rule_one(
        {"citation_key": "k2", "title": "A sufficiently long title"}, refs
    ) == ("ref.1", "exact_title")
    assert match_rule_one(
        {"citation_key": "k3", "title": "Completely unrelated words here"}, refs
    )[0] is None

    write_json(tmp_path / "bibtex.json", [
        {"arxiv_id": "paper.1", "citation_key": "k1", "doi": "10.1234/abc", "title": "Whatever"},
        {"arxiv_id": "paper.1", "citation_key": "k2", "title": "A sufficiently long title"},
    ])
    write_json(tmp_path / "references.json", refs)
    counts = count_match_rules(tmp_path)
    assert counts.get("exact_doi") == 1
    assert counts.get("exact_title") == 1


# ---------------------------------------------------------------------------
# 4. Test Đặc trưng (features.py)
# ---------------------------------------------------------------------------
def test_features_dimensions():
    bib = {"title_norm": "deep residual learning for image recognition", "authors_norm": ["he, k"], "year_norm": 2016}
    ref = {"title_norm": "deep residual learning for image recognition", "authors_norm": ["he, k"], "year_norm": 2016}

    vec = pair_feature_vector(bib, ref)
    names = feature_names()
    assert len(vec) == len(names)
    assert len(vec) == 14  # Đầy đủ 14 đặc trưng
    assert title_similarity(bib, ref) >= 0.99
    assert author_overlap(bib, ref) == 1.0
    assert year_distance(bib, ref) == 0.0


def test_feature_doi_match_normalizes_prefixes():
    bib = {"title_norm": "a paper", "doi": "https://doi.org/10.1/ABC"}
    ref = {"title_norm": "a paper", "doi": "doi:10.1/abc"}
    names = feature_names()
    vec = pair_feature_vector(bib, ref)
    assert vec[names.index("doi_match")] == 1.0


def test_author_first_match_compares_surname_across_name_formats():
    bib = {"title_norm": "same title", "authors_norm": ["Smith, J"]}
    ref = {"title_norm": "same title", "authors_norm": ["Jane Smith"]}
    names = feature_names()
    vec = pair_feature_vector(bib, ref)
    assert vec[names.index("author_first_match")] == 1.0


def test_feature_year_missing_sentinel():
    bib = {"title_norm": "a paper", "year_norm": None}
    ref = {"title_norm": "a paper", "year_norm": 2020}
    assert year_distance(bib, ref) == -1.0
    names = feature_names()
    vec = pair_feature_vector(bib, ref)
    assert vec[names.index("year_diff")] == 99.0
    assert vec[names.index("year_missing")] == 1.0


# ---------------------------------------------------------------------------
# 5. Test Bảng dữ liệu cặp huấn luyện (dataset.py)
# ---------------------------------------------------------------------------
def test_build_paper_pairs():
    arxiv_id = "test.001"
    bibs = [
        {"citation_key": "k1", "title": "Paper One", "authors": ["Author A"], "year": 2021},
        {"citation_key": "k2", "title": "Paper Two", "authors": ["Author B"], "year": 2022},
    ]
    refs = [
        {"ref_arxiv_id": "ref.101", "ref_title": "Paper One", "ref_authors": ["Author A"], "ref_submission_date": "2021"},
        {"ref_arxiv_id": "ref.102", "ref_title": "Paper Extra", "ref_authors": ["Author C"], "ref_submission_date": "2020"},
    ]
    labels = [
        {"citation_key": "k1", "groundtruth_arxiv_id": "ref.101", "source": "manual"},
        {"citation_key": "k2", "groundtruth_arxiv_id": None, "label_status": "unknown", "source": "manual"},
    ]

    pairs = build_paper_pairs(arxiv_id, bibs, refs, labels, partition="train")
    assert len(pairs) == 2  # chỉ entry k1 có nhãn xác định được tạo cặp
    # Cặp k1 - ref.101 phải có label = 1
    match_pairs = [p for p in pairs if p["citation_key"] == "k1" and p["ref_arxiv_id"] == "ref.101"]
    assert match_pairs[0]["label"] == 1
    # Cặp k1 - ref.102 label = 0
    neg_pairs = [p for p in pairs if p["citation_key"] == "k1" and p["ref_arxiv_id"] == "ref.102"]
    assert neg_pairs[0]["label"] == 0
    # k2 có groundtruth None -> bị bỏ khỏi dataset, không biến thành negative
    k2_pairs = [p for p in pairs if p["citation_key"] == "k2"]
    assert k2_pairs == []


def test_gt_null_review_states_and_gt_outside_pool():
    bibs = [{"citation_key": key, "title": "Different title"} for key in ("known_none", "unknown", "outside")]
    refs = [
        {"ref_arxiv_id": "ref.1", "ref_title": "Candidate One"},
        {"ref_arxiv_id": "ref.3", "ref_title": "Candidate Two"},
    ]
    labels = [
        {"citation_key": "known_none", "groundtruth_arxiv_id": None, "label_status": "no_match", "source": "manual"},
        {"citation_key": "unknown", "groundtruth_arxiv_id": None, "label_status": "unknown", "source": "manual"},
        {"citation_key": "outside", "groundtruth_arxiv_id": "ref.2", "label_status": "no_match", "source": "manual"},
    ]
    pairs = build_paper_pairs("test.001", bibs, refs, labels, partition="train")

    # unknown không sinh pair; no_match và GT ngoài pool sinh hàng toàn 0.
    assert sorted({p["citation_key"] for p in pairs}) == ["known_none", "outside"]
    assert all(p["label"] == 0 for p in pairs)
    assert len([p for p in pairs if p["citation_key"] == "known_none"]) == 2

    outside = [p for p in pairs if p["citation_key"] == "outside"]
    assert len(outside) == 2
    assert {p["ref_arxiv_id"] for p in outside} == {"ref.1", "ref.3"}
    assert all(p["groundtruth_arxiv_id"] == "ref.2" for p in outside)
    with pytest.raises(ValueError, match="no_match.*candidate pool"):
        build_paper_pairs(
            "test.001", [{"citation_key": "bad", "title": "x"}], refs,
            [{"citation_key": "bad", "groundtruth_arxiv_id": "ref.1", "label_status": "no_match", "source": "manual"}],
            partition="train",
        )

    with pytest.raises(ValueError, match="unknown.*groundtruth_arxiv_id"):
        build_paper_pairs(
            "test.001", [{"citation_key": "bad", "title": "x"}], refs,
            [{"citation_key": "bad", "groundtruth_arxiv_id": "ref.1", "label_status": "unknown"}],
            partition="train",
        )


def test_build_paper_pairs_rejects_feature_dimension_mismatch(monkeypatch):
    monkeypatch.setattr(dataset_module, "pair_feature_vector", lambda *args, **kwargs: [0.0])
    with pytest.raises(ValueError, match="Feature dimension mismatch"):
        build_paper_pairs(
            "test.001",
            [{"citation_key": "k1", "title": "x"}],
            [{"ref_arxiv_id": "ref.1", "ref_title": "candidate"}],
            [{"citation_key": "k1", "groundtruth_arxiv_id": "ref.1", "label_status": "match"}],
            partition="train",
        )


def _write_pipeline_fixture(tmp_path):
    """Dataset nhỏ đủ quota: 5 manual × 20 + 2 auto × 10."""
    tables = tmp_path / "tables"
    labels_dir = tmp_path / "labels"
    tables.mkdir()

    bib_rows = []
    ref_rows = []
    manual_labels = {}
    for i in range(1, 6):
        pid = f"man.{i:03d}"
        # man.001 cần >=20 cặp match nên thêm 2 entry no_match (không tính quota).
        keys = [f"k{j}" for j in range(22 if i == 1 else 20)]
        for key in keys:
            bib_rows.append({
                "arxiv_id": pid, "citation_key": key, "title": f"Title {key}",
                "authors": ["A, B"], "year": 2020,
            })
        for ref_id in ("ref.1", "ref.2", "ref.3"):
            ref_rows.append({
                "arxiv_id": pid, "ref_arxiv_id": ref_id,
                "ref_title": f"Ref {ref_id}", "ref_authors": ["A, B"],
                "ref_submission_date": "2020-01-01",
            })
        rows = []
        for j, key in enumerate(keys):
            if i == 1 and j >= 20:
                rows.append({"citation_key": key, "groundtruth_arxiv_id": None, "label_status": "no_match", "source": "manual"})
            else:
                rows.append({"citation_key": key, "groundtruth_arxiv_id": "ref.1", "label_status": "match", "source": "manual"})
        manual_labels[pid] = rows

    auto_labels = {}
    for i in range(1, 3):
        pid = f"auto.{i:03d}"
        keys = [f"ak{j}" for j in range(10)]
        for j, key in enumerate(keys):
            bib_rows.append({
                "arxiv_id": pid, "citation_key": key,
                "title": "Ref ref.1" if j < 5 else f"Auto {key}",
                "authors": ["C, D"], "year": 2021,
            })
        for ref_id in ("ref.1", "ref.2", "ref.3"):
            ref_rows.append({
                "arxiv_id": pid, "ref_arxiv_id": ref_id,
                "ref_title": f"Ref {ref_id}", "ref_authors": ["C, D"],
                "ref_submission_date": "2021-01-01",
            })
        rows = []
        for j, key in enumerate(keys):
            if j < 5:
                rows.append({"citation_key": key, "groundtruth_arxiv_id": "ref.1", "label_status": "match", "source": "auto"})
            else:
                rows.append({
                    "citation_key": key, "groundtruth_arxiv_id": None,
                    "label_status": "unknown",
                    "null_reason": "no_match_meets_heuristic_threshold",
                    "source": "auto",
                })
        auto_labels[pid] = rows

    write_json(tables / "bibtex.json", bib_rows)
    write_json(tables / "references.json", ref_rows)
    for pid, rows in manual_labels.items():
        save_labels(pid, rows, labels_dir)
    for pid, rows in auto_labels.items():
        save_labels(pid, rows, labels_dir)
    return tables, labels_dir


def test_pipeline_query_stats_match_parquet(tmp_path):
    import pandas as pd

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    summary = run_preparation_pipeline(
        tables_dir=tables,
        labels_dir=labels_dir,
        k=1,
        seed=42,
        prepared_dataset_dir=out_dir,
        n_publications_total=7,
    )
    report = summary["audit"]
    assert report["query_totals"] == {
        "total": 122,
        "match": 110,
        "no_match": 2,
        "auto_no_match": 10,
        "unknown": 0,
        "gt_outside_candidate_pool": 0,
        "queries_with_pairs": 122,
        "queries_without_pairs": 0,
    }
    assert report["evaluation_scope"]["candidate_coverage"] == pytest.approx(1.0)
    assert report["evaluation_scope"]["mrr_at_5_evaluated_denominator"] == 110
    assert report["evaluation_scope"]["mrr_at_5_strict_denominator"] == 122
    assert report["automatic_no_match_queries"] == 10
    assert report["weak_negative_queries"] == 10
    assert report["weak_negative_pairs"] == 30
    assert report["negative_pairs_total"] == 366 - 110
    assert report["automatic_queries_unresolved"] == 0
    assert report["automatic_labeling_complete"] is True
    assert report["evaluation_scope"]["by_partition"]["test"]["mrr_at_5_strict_denominator"] == report["query_stats_by_partition"]["test"]["total"]

    frame = pd.read_parquet(out_dir / "dataset_pairs.parquet")
    pair_keys = set(zip(frame["arxiv_id"], frame["citation_key"]))
    assert len(pair_keys) == report["queries_with_candidate_pairs"] == 122
    assert int(frame["label"].sum()) == 110

    # Automatic abstentions become auditable all-zero heuristic labels.
    auto_no_match_keys = {(f"auto.{i:03d}", f"ak{j}") for i in (1, 2) for j in range(5, 10)}
    assert auto_no_match_keys.issubset(pair_keys)
    auto_negatives = frame[
        frame.apply(lambda row: (row["arxiv_id"], row["citation_key"]) in auto_no_match_keys, axis=1)
    ]
    assert len(auto_negatives) == 30 and (auto_negatives["label"] == 0).all()

    # no_match là hàng toàn 0.
    no_match = frame[(frame["arxiv_id"] == "man.001") & frame["citation_key"].isin(["k20", "k21"])]
    assert len(no_match) == 6 and (no_match["label"] == 0).all()
    positive = frame[(frame["arxiv_id"] == "man.002") & (frame["citation_key"] == "k0")]
    assert len(positive) == 3 and int(positive["label"].sum()) == 1

    # Thống kê theo split cộng lại phải khớp tổng.
    by_partition = report["query_stats_by_partition"]
    assert sum(v["total"] for v in by_partition.values()) == 122
    assert sum(v["queries_with_pairs"] for v in by_partition.values()) == 122


def test_validate_label_quota_rejects_outside_pool_matches():
    """20 status match nhưng 1 GT ngoài pool ⇒ chỉ 19 cặp in-pool, phải fail."""
    labels = {}
    for i in range(5):
        pid = f"paper.{i}"
        rows = [
            {
                "citation_key": f"k{j}",
                "groundtruth_arxiv_id": "ref.ok",
                "label_status": "match",
                "source": "manual",
            }
            for j in range(20)
        ]
        if i == 0:
            rows[0]["groundtruth_arxiv_id"] = "ref.outside"
        labels[pid] = rows

    with pytest.raises(ValueError, match="in-pool"):
        validate_label_quota(
            labels,
            n_publications_total=25,
            k=1,
            candidate_refs={pid: {"ref.ok"} for pid in labels},
        )


def test_manual_import_preserves_unknown_and_no_match(tmp_path):
    csv_path = tmp_path / "review.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["citation_key", "groundtruth_arxiv_id", "suggested_ref_arxiv_id", "review_status"])
        writer.writeheader()
        writer.writerow({"citation_key": "unknown", "suggested_ref_arxiv_id": "ref.1", "review_status": "unknown"})
        writer.writerow({"citation_key": "none", "suggested_ref_arxiv_id": "ref.2", "review_status": "no_match"})
    rows = read_json(import_manual_csv(csv_path, "test.007", labels_dir=tmp_path / "labels"))
    assert [(r["citation_key"], r["label_status"], r["groundtruth_arxiv_id"]) for r in rows] == [
        ("unknown", "unknown", None), ("none", "no_match", None)
    ]


def test_build_paper_pairs_dedups_reference_arxiv_ids():
    arxiv_id = "test.002"
    bibs = [{"citation_key": "k1", "title": "Paper One", "authors": ["Author A"], "year": 2021}]
    refs = [
        {"ref_arxiv_id": "ref.101", "ref_title": "Paper One", "ref_authors": ["Author A"], "ref_submission_date": "2021"},
        {"ref_arxiv_id": "ref.101", "ref_title": "Paper One (duplicate row)", "ref_authors": ["Author A"], "ref_submission_date": "2021"},
        {"ref_arxiv_id": "ref.102", "ref_title": "Paper Extra", "ref_authors": ["Author C"], "ref_submission_date": "2020"},
    ]
    labels = [{"citation_key": "k1", "groundtruth_arxiv_id": "ref.101", "source": "manual"}]

    pairs = build_paper_pairs(arxiv_id, bibs, refs, labels, partition="train")
    assert len(pairs) == 2  # 1 bib x 2 unique refs, không nhân đôi ref.101
    assert sorted(p["ref_arxiv_id"] for p in pairs) == ["ref.101", "ref.102"]


def test_build_citation_context_and_cite_count_feature():
    elements = [
        {"arxiv_id": "test.003", "kind": "paragraph", "content": r"See \cite{k1,k2} and \citep[p.~2]{k1}."},
        {"arxiv_id": "test.003", "kind": "sentence", "content": r"Again \citet*{k1}."},
    ]
    contexts = build_citation_context_map(elements)
    assert contexts["test.003"]["k1"]["cite_count"] == 3.0
    assert contexts["test.003"]["k2"]["cite_count"] == 1.0

    bibs = [{"citation_key": "k1", "title": "Paper One", "authors": ["Author A"], "year": 2021}]
    refs = [{"ref_arxiv_id": "ref.101", "ref_title": "Paper One", "ref_authors": ["Author A"], "ref_submission_date": "2021"}]
    labels = [{"citation_key": "k1", "groundtruth_arxiv_id": "ref.101", "source": "manual"}]

    pairs = build_paper_pairs(
        "test.003", bibs, refs, labels, partition="train",
        citation_context=contexts["test.003"],
    )
    assert pairs[0]["cite_count"] == 3.0


def test_manual_template_does_not_autofill_groundtruth(tmp_path):
    bib_path = tmp_path / "bibtex.jsonl"
    ref_path = tmp_path / "references.jsonl"
    write_jsonl(bib_path, [{
        "arxiv_id": "test.004",
        "citation_key": "k1",
        "bib_title": "Attention Is All You Need",
        "title": "Attention Is All You Need",
        "authors": ["Vaswani, Ashish"],
        "year": 2017,
    }])
    write_jsonl(ref_path, [{
        "arxiv_id": "test.004",
        "ref_arxiv_id": "1706.03762",
        "ref_title": "Attention Is All You Need",
        "ref_authors": ["Ashish Vaswani"],
        "ref_submission_date": "2017-06-12",
    }])

    out_csv = tmp_path / "test.004.csv"
    export_manual_template("test.004", out_csv, bibtex_path=bib_path, references_path=ref_path)

    with out_csv.open(encoding="utf-8-sig", newline="") as fh:
        row = next(csv.DictReader(fh))
    assert row["suggested_ref_arxiv_id"] == "1706.03762"
    assert row["suggested_score"]
    assert row["groundtruth_arxiv_id"] == ""
    assert row["review_status"] == "unknown"
    assert "is_verified" not in row


def test_import_manual_csv_uses_only_nonempty_groundtruth(tmp_path):
    csv_path = tmp_path / "test.005.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["citation_key", "groundtruth_arxiv_id", "suggested_ref_arxiv_id"])
        writer.writeheader()
        writer.writerow({"citation_key": "k1", "groundtruth_arxiv_id": "ref.1", "suggested_ref_arxiv_id": "ref.9"})
        writer.writerow({"citation_key": "k2", "groundtruth_arxiv_id": "", "suggested_ref_arxiv_id": "ref.2"})

    labels_dir = tmp_path / "labels"
    out_file = import_manual_csv(csv_path, "test.005", labels_dir=labels_dir)
    rows = read_json(out_file)
    assert [r["citation_key"] for r in rows] == ["k1", "k2"]
    assert rows[0]["groundtruth_arxiv_id"] == "ref.1"
    assert rows[1]["label_status"] == "unknown"

    legacy_csv = tmp_path / "test.006.csv"
    with legacy_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["citation_key", "groundtruth_arxiv_id"])
        writer.writeheader()
        writer.writerow({"citation_key": "k1", "groundtruth_arxiv_id": "ref.1"})
    legacy_output = import_manual_csv(legacy_csv, "test.006", labels_dir=labels_dir)
    assert read_json(legacy_output)[0]["groundtruth_arxiv_id"] == "ref.1"


def test_manual_import_review_status(tmp_path):
    csv_path = tmp_path / "verified.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["citation_key", "groundtruth_arxiv_id", "suggested_ref_arxiv_id", "review_status"],
        )
        writer.writeheader()
        writer.writerow({"citation_key": "match", "groundtruth_arxiv_id": "ref.1", "suggested_ref_arxiv_id": "ref.9", "review_status": "match"})
        writer.writerow({"citation_key": "outside", "groundtruth_arxiv_id": "ref.8", "suggested_ref_arxiv_id": "ref.9", "review_status": "no_match"})
        writer.writerow({"citation_key": "none", "groundtruth_arxiv_id": "", "suggested_ref_arxiv_id": "ref.2", "review_status": "no_match"})
        writer.writerow({"citation_key": "uncertain", "groundtruth_arxiv_id": "", "suggested_ref_arxiv_id": "ref.3", "review_status": "unknown"})
        writer.writerow({"citation_key": "pending", "groundtruth_arxiv_id": "", "suggested_ref_arxiv_id": "ref.4", "review_status": "unknown"})

    rows = read_json(import_manual_csv(csv_path, "test.008", labels_dir=tmp_path / "labels"))
    assert [(r["label_status"], r["groundtruth_arxiv_id"]) for r in rows] == [
        ("match", "ref.1"),
        ("no_match", "ref.8"),
        ("no_match", None),
        ("unknown", None),
        ("unknown", None),
    ]

    invalid_csv = tmp_path / "invalid_status.csv"
    with invalid_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["citation_key", "groundtruth_arxiv_id", "review_status"])
        writer.writeheader()
        writer.writerow({"citation_key": "k1", "groundtruth_arxiv_id": "ref.1", "review_status": "unknown"})
    with pytest.raises(ValueError, match="review_status"):
        import_manual_csv(invalid_csv, "test.009", labels_dir=tmp_path / "labels")

# ---------------------------------------------------------------------------
# 6. Test Phân chia tập (split.py)
# ---------------------------------------------------------------------------
def test_split_publications():
    labels = {
        f"man_{i}": [{"citation_key": "k1", "source": "manual"}] for i in range(5)
    }
    labels.update({
        f"auto_{i}": [{"citation_key": "k1", "source": "auto"}] for i in range(3)
    })

    part_map = split_publications(labels, seed=42, k=1)
    test_papers = [pid for pid, p in part_map.items() if p == "test"]
    valid_papers = [pid for pid, p in part_map.items() if p == "valid"]
    train_papers = [pid for pid, p in part_map.items() if p == "train"]

    # Test phải có đúng 1 manual + 1 auto
    assert len(test_papers) == 2
    assert any(p.startswith("man_") for p in test_papers)
    assert any(p.startswith("auto_") for p in test_papers)

    # Valid phải có đúng 1 manual + 1 auto
    assert len(valid_papers) == 2
    assert any(p.startswith("man_") for p in valid_papers)
    assert any(p.startswith("auto_") for p in valid_papers)

    # Train chứa phần còn lại
    assert len(train_papers) == 4


def test_split_rejects_invalid_k():
    with pytest.raises(ValueError, match="k phải >= 1"):
        split_publications({}, seed=42, k=0)


def test_build_paper_pairs_normalizes_gt_version_suffix():
    from src.m3_matching.dataset import build_paper_pairs

    bibs = [
        {"arxiv_id": "2401.00001", "citation_key": "k1", "title": "Paper A", "authors": ["A, B"], "year": 2023},
    ]
    refs = [
        {"arxiv_id": "2401.00001", "ref_arxiv_id": "2301.12345", "ref_title": "Paper A", "ref_authors": ["A, B"], "ref_submission_date": "2023-01-01"},
    ]
    labels = [
        {"citation_key": "k1", "groundtruth_arxiv_id": "arXiv:2301.12345v2", "source": "manual"},
    ]
    pairs = build_paper_pairs("2401.00001", bibs, refs, labels, partition="test")
    assert len(pairs) == 1
    assert pairs[0]["groundtruth_arxiv_id"] == "2301.12345"
    assert pairs[0]["label"] == 1


def test_validate_label_quota_rejects_zero_match_manual_paper():
    labels = {}
    for i in range(1, 6):
        labels[f"manual_p{i}"] = [
            {
                "citation_key": f"k{j}",
                "groundtruth_arxiv_id": None,
                "label_status": "no_match",
                "source": "manual",
            }
            for j in range(20)
        ]
    for i in range(1, 3):
        labels[f"auto_p{i}"] = [
            {
                "citation_key": f"ak{j}",
                "groundtruth_arxiv_id": f"aref{j}",
                "label_status": "match",
                "source": "auto",
            }
            for j in range(10)
        ]
    with pytest.raises(ValueError, match="0 cặp match"):
        validate_label_quota(labels, n_publications_total=20, k=1)


def test_load_labels_skips_empty_manual_file(tmp_path):
    manual = tmp_path / "manual"
    manual.mkdir()
    write_json(manual / "empty.json", [])
    write_json(manual / "ok.json", [
        {
            "citation_key": "k1",
            "groundtruth_arxiv_id": "ref.1",
            "label_status": "match",
            "source": "manual",
        }
    ])

    labels = load_labels(tmp_path)
    assert "empty" not in labels
    assert "ok" in labels


def test_pipeline_refuses_overwrite_existing_snapshot(tmp_path):
    import hashlib

    def tree_hashes(root):
        return {
            str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )

    labels_before = tree_hashes(labels_dir)
    tables_before = tree_hashes(tables)
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )

    # Guard phải chạy trước mọi mutation: nhãn auto và tables không được đổi.
    assert tree_hashes(labels_dir) == labels_before
    assert tree_hashes(tables) == tables_before


def test_pipeline_records_source_hash_and_total(tmp_path):
    import hashlib

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    write_json(
        tables / "references_raw_response.json",
        [{"arxiv_id": "man.001", "ref_s2_id": "s2", "ref_doi": "10.1000/x"}],
    )
    out_dir = tmp_path / "prepared"
    summary = run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )

    report = read_json(out_dir / "dataset_report.json")
    assert report["n_publications_total"] == 7
    assert report["seed"] == 42 and report["k"] == 1
    assert report["labels_sha256_before"]
    assert report["labels_sha256_after"]
    assert report["partition_map_sha256"]
    assert report["input_sha256"]["bibtex.json"] == hashlib.sha256(
        (tables / "bibtex.json").read_bytes()
    ).hexdigest()
    assert report["input_sha256"]["references.json"] == hashlib.sha256(
        (tables / "references.json").read_bytes()
    ).hexdigest()
    assert report["input_sha256"]["references_raw_response.json"] == hashlib.sha256(
        (tables / "references_raw_response.json").read_bytes()
    ).hexdigest()

    schema = read_json(out_dir / "schema.json")
    assert schema["row_counts"]["dataset_pairs"] == 366
    manifest = read_json(out_dir / "manifest.json")
    assert manifest["completion"] is True
    assert summary["output_sha256"]["manifest.json"] == hashlib.sha256(
        (out_dir / "manifest.json").read_bytes()
    ).hexdigest()
    assert manifest["input_sha256"]["references_raw_response.json"]


def test_pipeline_cleans_staging_on_write_failure(tmp_path, monkeypatch):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    labels_before = _tree_hashes(labels_dir)

    def boom(*args, **kwargs):
        raise RuntimeError("simulated write failure")

    monkeypatch.setattr(prepare_module, "generate_training_dataset", boom)
    with pytest.raises(RuntimeError, match="simulated write failure"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )

    assert not out_dir.exists()
    assert not list(tmp_path.glob("prepared.staging-*"))
    assert _tree_hashes(labels_dir) == labels_before


def test_pipeline_keeps_empty_manual_paper_out_of_auto(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    # man.005 đã được chọn manual nhưng file rỗng: không được tự chuyển auto.
    (labels_dir / "manual" / "man.005.json").write_text("[]", encoding="utf-8")
    out_dir = tmp_path / "prepared"

    with pytest.raises(ValueError, match="man.005"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )

    assert not (labels_dir / "automatic" / "man.005.json").exists()


def test_pipeline_uses_explicit_staging_dir_and_lock(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    stage_dir = tmp_path / "stage"
    summary = run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
        staging_dir=stage_dir,
    )
    assert summary["publish_mode"] == "rename"
    assert not stage_dir.exists()
    assert (out_dir / "manifest.json").is_file()
    assert not (tmp_path / "prepared.lock").exists()


def test_pipeline_lock_blocks_concurrent_run(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    (tmp_path / "prepared.lock").write_text("other-process", encoding="utf-8")
    with pytest.raises(RuntimeError, match="lock"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )
    assert not out_dir.exists()


def test_pipeline_copy_verify_when_cross_device(tmp_path, monkeypatch):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    monkeypatch.setattr(prepare_module, "_same_device", lambda *_a: False)
    summary = run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    assert summary["publish_mode"] == "copy_verify_rename"
    assert (out_dir / "dataset_pairs.parquet").is_file()
    assert not list(tmp_path.glob("prepared.publish-*"))


def test_pipeline_cleans_staging_on_late_failure(tmp_path, monkeypatch):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    labels_before = _tree_hashes(labels_dir)

    def boom(*args, **kwargs):
        raise RuntimeError("late report failure")

    monkeypatch.setattr(prepare_module, "build_query_stats", boom)
    with pytest.raises(RuntimeError, match="late report failure"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )

    assert not out_dir.exists()
    assert not list(tmp_path.glob("prepared.staging-*"))
    assert _tree_hashes(labels_dir) == labels_before
    assert not (tmp_path / "prepared.lock").exists()


def test_weak_negative_variants_drop_and_downweight(tmp_path):
    import pandas as pd

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    weak_dir = tmp_path / "weak"
    report = create_weak_negative_variants(
        out_dir, weak_dir, keep_fraction=0.5, seed=42
    )

    train = pd.read_parquet(out_dir / "train_pairs.parquet")
    drop = pd.read_parquet(weak_dir / "train_pairs_weakdrop.parquet")
    down = pd.read_parquet(weak_dir / "train_pairs_weakdown.parquet")
    weak_keys = {(f"auto.{i:03d}", f"ak{j}") for i in (1, 2) for j in range(5, 10)}

    assert report["weak_queries_total"] == 10
    assert (weak_dir / "weak_negative_variants.json").is_file()
    assert not {(a, c) for a, c in zip(drop["arxiv_id"], drop["citation_key"])} & weak_keys
    assert int(drop["label"].sum()) == int(train["label"].sum())
    assert len(drop) <= len(train)
    assert int(down["label"].sum()) == int(train["label"].sum())
    assert len(down) <= len(train)
    assert report["splits"]["train"]["weakdrop"]["positive_rows"] == int(train["label"].sum())

    weak_dir_2 = tmp_path / "weak2"
    report_2 = create_weak_negative_variants(
        out_dir, weak_dir_2, keep_fraction=0.5, seed=42
    )
    assert (
        report_2["splits"]["train"]["weakdown"]["output_rows"]
        == report["splits"]["train"]["weakdown"]["output_rows"]
    )


def test_weak_negative_variants_reject_test_split(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    with pytest.raises(ValueError, match="Test"):
        create_weak_negative_variants(
            out_dir, tmp_path / "weak_test", splits=("test",)
        )


def test_audit_snapshot_passes_and_detects_corruption(tmp_path):
    import pyarrow.parquet as pq

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    report = audit_prepared_snapshot(out_dir, tables)
    assert report["status"] == "PASS", report["errors"]

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    table = pq.read_table(out_dir / "train_pairs.parquet").to_pylist()
    table[0]["ref_arxiv_id"] = "ref.not.in.pool"
    pq.write_table(
        __import__("pyarrow").Table.from_pylist(table), bad_dir / "train_pairs.parquet"
    )
    for split in ("valid", "test"):
        (out_dir / f"{split}_pairs.parquet").replace(bad_dir / f"{split}_pairs.parquet")
    bad = audit_prepared_snapshot(bad_dir, tables)
    assert bad["status"] == "FAIL"


def test_doi_ablation_variant_zeroes_feature(tmp_path):
    import pandas as pd

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    abl_dir = tmp_path / "doi_ablation"
    report = create_doi_ablation_variant(out_dir, abl_dir)
    assert report["feature"] == "doi_match"
    train = pd.read_parquet(abl_dir / "train_pairs_doi0.parquet")
    source = pd.read_parquet(out_dir / "train_pairs.parquet")
    assert len(train) == len(source)
    assert (train["doi_match"] == 0).all()

    with pytest.raises(ValueError, match="Test"):
        create_doi_ablation_variant(out_dir, tmp_path / "doi_test", splits=("test",))


def _tree_hashes(root):
    import hashlib
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(pathlib.Path(root).rglob("*"))
        if path.is_file()
    }


def test_pipeline_missing_n_total_does_not_mutate_labels(tmp_path):
    import pathlib

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    before = _tree_hashes(labels_dir)
    with pytest.raises(ValueError, match="n_publications_total"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=tmp_path / "prepared",
        )
    assert _tree_hashes(labels_dir) == before


def test_pipeline_nonempty_staging_does_not_mutate_labels(tmp_path):
    import pathlib

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    staging = tmp_path / "stage"
    staging.mkdir()
    (staging / "sentinel").write_text("x", encoding="utf-8")
    before = _tree_hashes(labels_dir)
    with pytest.raises(FileExistsError, match="Staging dir is not empty"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=tmp_path / "prepared",
            staging_dir=staging, n_publications_total=7,
        )
    assert _tree_hashes(labels_dir) == before


def test_validate_label_quota_rejects_match_with_null_gt():
    labels = {}
    for i in range(5):
        pid = f"paper.{i}"
        labels[pid] = [
            {
                "citation_key": f"k{j}",
                "groundtruth_arxiv_id": "ref.ok",
                "label_status": "match",
                "source": "manual",
            }
            for j in range(20)
        ]
    labels["paper.0"][0]["groundtruth_arxiv_id"] = None
    with pytest.raises(ValueError, match="thiếu"):
        validate_label_quota(labels, n_publications_total=25, k=1)


def test_validate_label_quota_rejects_manual_key_outside_bibtex():
    labels = {}
    bibtex_keys = {}
    for i in range(5):
        pid = f"paper.{i}"
        keys = [f"k{j}" for j in range(21)]
        bibtex_keys[pid] = set(keys)
        labels[pid] = [
            {
                "citation_key": key,
                "groundtruth_arxiv_id": "ref.ok",
                "label_status": "match",
                "source": "manual",
            }
            for key in keys
        ]
    labels["paper.0"][0]["citation_key"] = "not_in_bib"
    with pytest.raises(ValueError, match="không có trong BibTeX"):
        validate_label_quota(
            labels, n_publications_total=25, k=1, bibtex_keys=bibtex_keys
        )


def test_pipeline_membership_fail_closed(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    expected = {
        "man.001", "man.002", "man.003", "man.004",
        "auto.001", "auto.002", "foreign.001",
    }
    with pytest.raises(ValueError, match="ngoài danh sách M1"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=tmp_path / "prepared",
            n_publications_total=7, expected_publication_ids=expected,
        )


def test_validate_label_quota_rejects_auto_over_remaining():
    labels = {}
    for i in range(5):
        pid = f"man.{i}"
        labels[pid] = [
            {
                "citation_key": f"k{j}",
                "groundtruth_arxiv_id": "ref.ok",
                "label_status": "match",
                "source": "manual",
            }
            for j in range(20)
        ]
    for i in range(3):
        pid = f"auto.{i}"
        labels[pid] = [
            {"citation_key": "k", "label_status": "auto_no_match", "source": "auto"}
        ]
    with pytest.raises(ValueError, match="vượt quá remaining"):
        validate_label_quota(labels, n_publications_total=7, k=1)


def test_pipeline_require_elements_rejects_missing(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    with pytest.raises(FileNotFoundError, match="elements path"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=tmp_path / "prepared",
            n_publications_total=7, require_elements=True,
        )


def test_pipeline_split_failure_cleans_labels_staging(tmp_path, monkeypatch):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    labels_before = _tree_hashes(labels_dir)

    def boom(*args, **kwargs):
        raise RuntimeError("split failure")

    monkeypatch.setattr(prepare_module, "split_publications", boom)
    with pytest.raises(RuntimeError, match="split failure"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )

    assert _tree_hashes(labels_dir) == labels_before
    assert not list(tmp_path.glob("labels.staging-*"))
    assert not out_dir.exists()


def test_pipeline_labels_hash_includes_manual(tmp_path):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    report = read_json(out_dir / "dataset_report.json")
    expected = prepare_module._label_hashes(labels_dir)
    assert report["labels_sha256_after"] == expected
    assert any("/manual/" in key for key in expected)


def test_pipeline_rolls_back_snapshot_if_commit_labels_fails(tmp_path, monkeypatch):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    labels_before = _tree_hashes(labels_dir)

    def boom(*args, **kwargs):
        raise RuntimeError("commit labels failure")

    monkeypatch.setattr(prepare_module, "_commit_auto_labels", boom)
    with pytest.raises(RuntimeError, match="commit labels failure"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )

    assert not (out_dir / "manifest.json").exists()
    assert _tree_hashes(labels_dir) == labels_before
    assert not list(tmp_path.glob("labels.staging-*"))
    assert not (tmp_path / "prepared.lock").exists()


def test_pipeline_archives_source_bytes(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    assert (out_dir / "source"/"labels"/"manual"/"man.001.json").is_file()
    assert (out_dir / "source"/"labels"/"automatic"/"auto.001.json").is_file()
    assert (out_dir / "source"/"tables"/"bibtex.json").is_file()
    manifest = read_json(out_dir / "manifest.json")
    assert "source/labels/manual/man.001.json" in manifest["output_sha256"]
    assert "source/tables/bibtex.json" in manifest["output_sha256"]


def test_recover_labels_journal_commits_when_snapshot_exists(tmp_path):
    import src.m3_matching.prepare_dataset as prepare_module

    labels_dir = tmp_path / "labels"
    save_labels("man.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": "ref.1",
        "label_status": "match", "source": "manual",
    }], labels_dir)
    staging = tmp_path / "labels.staging-test"
    save_labels("auto.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": None,
        "label_status": "auto_no_match", "source": "auto",
    }], staging)
    snapshot = tmp_path / "prepared"
    snapshot.mkdir()
    run_id = "run-commit"
    expected = prepare_module._combined_label_hashes(labels_dir, staging)
    prepare_module._write_commit_journal(
        labels_dir, snapshot, staging, expected, run_id=run_id
    )
    write_json(snapshot / "manifest.json", {
        "run_id": run_id,
        "completion": True,
        "labels_sha256_after": expected,
    })

    prepare_module._recover_labels_journal(labels_dir)

    assert prepare_module._label_hashes(labels_dir) == expected
    assert not staging.exists()
    assert not prepare_module._commit_journal_path(labels_dir).exists()


def test_recover_labels_journal_rejects_other_snapshot_run(tmp_path):
    import src.m3_matching.prepare_dataset as prepare_module

    labels_dir = tmp_path / "labels"
    save_labels("man.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": "ref.1",
        "label_status": "match", "source": "manual",
    }], labels_dir)
    save_labels("auto.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": "ref.1",
        "label_status": "match", "source": "auto",
    }], labels_dir)
    before = prepare_module._label_hashes(labels_dir)

    staging = tmp_path / "labels.staging-new"
    save_labels("auto.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": "ref.2",
        "label_status": "match", "source": "auto",
    }], staging)
    expected = prepare_module._combined_label_hashes(labels_dir, staging)

    snapshot = tmp_path / "prepared"
    snapshot.mkdir()
    write_json(snapshot / "manifest.json", {
        "run_id": "run-old",
        "completion": True,
        "labels_sha256_after": before,
    })
    prepare_module._write_commit_journal(
        labels_dir, snapshot, staging, expected, run_id="run-new"
    )

    prepare_module._recover_labels_journal(labels_dir)

    assert prepare_module._label_hashes(labels_dir) == before
    assert not staging.exists()
    assert not prepare_module._commit_journal_path(labels_dir).exists()


def test_restore_auto_labels_removes_first_commit(tmp_path):
    import src.m3_matching.prepare_dataset as prepare_module

    labels_dir = tmp_path / "labels"
    save_labels("man.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": "ref.1",
        "label_status": "match", "source": "manual",
    }], labels_dir)
    before = prepare_module._label_hashes(labels_dir)
    staging = tmp_path / "labels.staging-first"
    save_labels("auto.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": None,
        "label_status": "auto_no_match", "source": "auto",
    }], staging)

    backup, had_automatic = prepare_module._commit_auto_labels(
        staging, labels_dir
    )
    assert backup is None
    assert had_automatic is False
    assert (labels_dir / "automatic").exists()

    prepare_module._restore_auto_labels(backup, labels_dir, had_automatic)

    assert not (labels_dir / "automatic").exists()
    assert prepare_module._label_hashes(labels_dir) == before


def test_recover_labels_journal_discards_without_snapshot(tmp_path):
    import src.m3_matching.prepare_dataset as prepare_module

    labels_dir = tmp_path / "labels"
    save_labels("man.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": "ref.1",
        "label_status": "match", "source": "manual",
    }], labels_dir)
    before = prepare_module._label_hashes(labels_dir)
    staging = tmp_path / "labels.staging-test"
    save_labels("auto.001", [{
        "citation_key": "k1", "groundtruth_arxiv_id": None,
        "label_status": "auto_no_match", "source": "auto",
    }], staging)
    prepare_module._write_commit_journal(
        labels_dir, tmp_path / "missing_snapshot", staging, {}
    )

    prepare_module._recover_labels_journal(labels_dir)

    assert prepare_module._label_hashes(labels_dir) == before
    assert not staging.exists()
    assert not prepare_module._commit_journal_path(labels_dir).exists()


def test_weak_negative_bundle_publishes_manifest(tmp_path):
    import hashlib

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    bundle_dir = tmp_path / "weak_bundle"
    report = create_weak_negative_bundle(
        out_dir, bundle_dir, keep_fraction=0.5, seed=42
    )
    assert (bundle_dir / "weak_negative_variants.json").is_file()
    assert report["output_sha256"]
    assert not list(tmp_path.glob("weak_bundle.tmp-*"))
    bundle_manifest = read_json(bundle_dir / "bundle_manifest.json")
    for name, expected in bundle_manifest["files"].items():
        actual = hashlib.sha256((bundle_dir / name).read_bytes()).hexdigest()
        assert actual == expected


def test_manual_import_refuses_active_pipeline_lock(tmp_path):
    csv_path = tmp_path / "review.csv"
    csv_path.write_text("citation_key,groundtruth_arxiv_id,review_status\\n", encoding="utf-8")
    labels_dir = tmp_path / "labels"
    (tmp_path / "labels.lock").write_text("busy", encoding="utf-8")
    with pytest.raises(RuntimeError, match="labels lock"):
        import_manual_csv(csv_path, "test.007", labels_dir=labels_dir)


def test_pipeline_rejects_m2_manifest_hash_mismatch(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    manifest = tmp_path / "m2_manifest.json"
    write_json(manifest, {"input_sha256": {"bibtex.json": "deadbeef"}})
    with pytest.raises(ValueError, match="M2 manifest lệch"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=tmp_path / "prepared",
            n_publications_total=7, m2_manifest_path=manifest,
        )


def test_pipeline_detects_manual_label_mutation(tmp_path, monkeypatch):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    original = prepare_module.build_query_stats

    def mutate_then_build(*args, **kwargs):
        path = labels_dir / "manual" / "man.001.json"
        rows = read_json(path)
        rows[0]["groundtruth_arxiv_id"] = "ref.2"
        write_json(path, rows)
        return original(*args, **kwargs)

    monkeypatch.setattr(prepare_module, "build_query_stats", mutate_then_build)
    with pytest.raises(RuntimeError, match="Manual labels bị thay đổi"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )
    assert not out_dir.exists()
    assert not list(tmp_path.glob("prepared.staging-*"))


def test_pipeline_recovers_journal_before_overwrite_guard(tmp_path):
    import src.m3_matching.prepare_dataset as prepare_module

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    out_dir.mkdir()
    run_id = "run-recovery"
    staging = labels_dir.with_name("labels.staging-test")
    save_labels("auto.999", [{
        "citation_key": "k0", "groundtruth_arxiv_id": None,
        "label_status": "auto_no_match", "source": "auto",
    }], staging)
    expected = prepare_module._combined_label_hashes(labels_dir, staging)
    prepare_module._write_commit_journal(
        labels_dir, out_dir, staging, expected, run_id=run_id
    )
    write_json(out_dir / "manifest.json", {
        "run_id": run_id,
        "completion": True,
        "labels_sha256_after": expected,
    })

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        run_preparation_pipeline(
            tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
            prepared_dataset_dir=out_dir, n_publications_total=7,
        )

    assert prepare_module._label_hashes(labels_dir) == expected
    assert not staging.exists()
    assert not prepare_module._commit_journal_path(labels_dir).exists()


def test_pipeline_writes_pre_publish_audit(tmp_path):
    import hashlib

    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    audit = read_json(out_dir / "audit_report.json")
    assert audit["status"] == "PASS"
    manifest = read_json(out_dir / "manifest.json")
    assert manifest["audit_status"] == "PASS"
    assert manifest["audit_sha256"] == hashlib.sha256(
        (out_dir / "audit_report.json").read_bytes()
    ).hexdigest()
    assert manifest["labels_sha256_after"] == read_json(
        out_dir / "dataset_report.json"
    )["labels_sha256_after"]


def test_audit_detects_groundtruth_mismatch(tmp_path):
    tables, labels_dir = _write_pipeline_fixture(tmp_path)
    out_dir = tmp_path / "prepared"
    run_preparation_pipeline(
        tables_dir=tables, labels_dir=labels_dir, k=1, seed=42,
        prepared_dataset_dir=out_dir, n_publications_total=7,
    )
    path = labels_dir / "manual" / "man.001.json"
    rows = read_json(path)
    rows[0]["groundtruth_arxiv_id"] = "ref.2"
    write_json(path, rows)

    report = audit_prepared_snapshot(
        out_dir, tables, labels_dir=labels_dir, verify_manifest=False
    )
    assert report["status"] == "FAIL"
    assert any("GT snapshot khác GT label gốc" in error for error in report["errors"])

