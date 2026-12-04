"""Masking Gate A checks against the M3 feature contract."""

import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.m3_matching.cleaning import prepare_reference_record
from src.m3_matching.ml_original import model as original_model, outputs as original_outputs
from src.m3_matching.ml_original import prepare as original_prepare, source_qa
from src.m3_matching.ml_masking.masking import GROUPS, MISSING, assignment, mask_bibtex, mask_vector, verify_policy
from src.m3_matching.ml_masking.model import snapshot
from src.m3_matching.ml_masking.preflight import bib_index, compare_features, load_split, raw_vector
from src.m3_matching.ml_masking.prepare import masked_batch, transform_partition

from test_m3_original_pipeline import make_sources

POLICY = Path(__file__).resolve().parents[1] / "configs/m3_pipeline2_masking/masking_policy.json"
ROOT = POLICY.parents[2]
sha = source_qa.sha


@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("bib", [
    {"title": "Graph layout", "authors": ["Ada Lovelace", "Alan Turing"], "year": "2020", "doi": "10.1234/a"},
    {"bib_title": "Graph Layout", "bib_authors": ["Lovelace, Ada"], "bib_year": "2020-01-01",
     "bib_doi": "https://doi.org/10.1234/A", "title_norm": "stale", "year_norm": 1900, "doi_norm": "stale"},
    {},
])
def test_raw_and_feature_mask_agree(group, bib):
    ref = prepare_reference_record({"ref_title": "Graph layout", "ref_authors": ["Ada Lovelace"],
                                    "ref_submission_date": "2020", "external_ids": {"DOI": "10.1234/a"}})
    original = raw_vector(mask_bibtex(bib, None), ref, 7.0)
    observed = raw_vector(mask_bibtex(bib, group), ref, 7.0)
    assert observed == mask_vector(original, group)
    assert mask_vector(observed, group) == observed
    assert {name: observed[name] for name in MISSING[group]} == MISSING[group]
    assert observed["cite_count"] == 7.0
    if not bib:
        assert original == observed


def test_seed_and_candidate_independence():
    assert verify_policy(POLICY)["seed"] == 42
    choices = [assignment("2601.00100", str(i)) for i in range(200)]
    assert set(choices) == {None, *GROUPS}
    assert choices == [assignment("2601.00100", str(i)) for i in range(200)]
    source = {"arxiv_id": "2601.00100", "citation_key": "same", "partition": "test"}
    pairs = [{**source, "ref_arxiv_id": str(i), "label": i % 2, "groundtruth_arxiv_id": str(i)}
             for i in range(8)]
    assert len({assignment(row["arxiv_id"], row["citation_key"]) for row in pairs}) == 1


def test_preflight_rejects_changed_inputs(tmp_path):
    policy = tmp_path / "masking_policy.json"
    policy.write_text(POLICY.read_text().replace('"seed": 42', '"seed": 43'), encoding="utf-8")
    with pytest.raises(ValueError, match="Unexpected masking policy"):
        verify_policy(policy)
    split = tmp_path / "split.csv"
    split.write_text("arxiv_id,partition\np,test\np,valid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        load_split(split, "wrong")
    with pytest.raises(ValueError, match="Duplicate publication"):
        load_split(split, sha(split))
    bibs = tmp_path / "bibtex.json"
    bibs.write_text(json.dumps([{"arxiv_id": "p", "citation_key": "k", "year": 2020},
                                {"arxiv_id": "p", "citation_key": " k ", "year": 2021}]), encoding="utf-8")
    ids, duplicate = bib_index(bibs)
    assert set(ids) == duplicate == {("p", "k")}


def test_feature_comparison_detects_disagreement():
    ref = prepare_reference_record({"ref_title": "Graph layout"})
    original = raw_vector(mask_bibtex({"title": "Graph layout"}, None), ref, 2)
    assert compare_features(original, original) == []
    assert compare_features(original, {**original, "title_len_diff_ratio": 1}) == ["title_len_diff_ratio"]


def synthetic_baseline(tmp_path):
    source, metadata, baseline = (tmp_path / name for name in ("source", "metadata", "original_fixture"))
    make_sources(source)
    inventory = source_qa.read_json(source / "drive_sources.json")
    metadata_ranges = {}
    for i in range(1, 6):
        ran = f"range_{i}"
        (metadata / ran).mkdir(parents=True)
        inputs = source / ran
        refs = source_qa.read_json(inputs / "references.json")
        for ref in refs:
            first = ref["ref_arxiv_id"] == "2401.00001"
            ref.update(ref_title="Graph layout" if first else "Other paper",
                       ref_authors=["Ada Lovelace" if first else "Alan Turing"],
                       ref_submission_date="2020" if first else "2021",
                       ref_doi="10.1234/a" if first else "10.1234/b")
        by_ref = {(r["arxiv_id"], r["ref_arxiv_id"]): prepare_reference_record(r) for r in refs}
        (inputs / "references.json").write_text(json.dumps(refs), encoding="utf-8")
        paths = {"references.json": inputs / "references.json",
                 "bibtex.json": metadata / ran / "bibtex.json",
                 "references_raw_response.json": metadata / ran / "references_raw_response.json"}
        bibs, prepared_rows = {}, []
        data = inputs / "dataset_pairs.parquet"
        for row in pq.read_table(data).to_pylist():
            pid, key, ref = (row[name] for name in ("arxiv_id", "citation_key", "ref_arxiv_id"))
            bib = bibs.setdefault((pid, key), {"arxiv_id": pid, "citation_key": key, "title": "Graph layout",
                                             "authors": ["Ada Lovelace"], "year": 2020, "doi": "10.1234/a"})
            row.update(raw_vector(mask_bibtex(bib, None), by_ref[pid, ref], 3))
            prepared_rows.append(row)
        pq.write_table(pa.Table.from_pylist(prepared_rows), data, row_group_size=13)
        source_qa.write_json(paths["bibtex.json"], list(bibs.values()))
        source_qa.write_json(paths["references_raw_response.json"], refs)
        evidence = {name: {"sha256": sha(path), "size_bytes": path.stat().st_size} for name, path in paths.items()}
        metadata_ranges[ran] = evidence
        inventory["ranges"][f"R{i}"]["reference"] = evidence["references.json"]
        inventory["ranges"][f"R{i}"]["pairs"] = {"sha256": sha(data), "size_bytes": data.stat().st_size}
    (source / "drive_sources.json").write_text(json.dumps(inventory), encoding="utf-8")
    source_qa.write_json(metadata / "drive_metadata.json", {"ranges": metadata_ranges})
    qa = source_qa.audit_sources(source)
    assert qa["status"] == "PASS"
    original_audit = source / "source_audit_verified.json"
    source_qa.write_json(original_audit, qa)
    history = tmp_path / "history.csv"
    history.write_text("arxiv_id,partition\n2601.00105,test\n", encoding="utf-8")
    original_prepare.prepare(source, original_audit, baseline, [history], 1)
    original_model.train(baseline)
    original_model.test(baseline)
    original_outputs.export(baseline)
    original_outputs.audit(baseline, source)
    return source, metadata, baseline


def test_batch_mask_identity():
    ref = prepare_reference_record({"ref_title": "Graph layout"})
    vector = raw_vector(mask_bibtex({"title": "Graph layout", "year": 2020}, None), ref, 4)
    batch = pa.RecordBatch.from_pylist([vector, vector])
    transformed, changed = masked_batch(batch, np.array([0, 1]))
    assert transformed.to_pylist() == [vector, mask_vector(vector, "title")]
    assert changed.tolist() == [False, True]
    again, changed = masked_batch(transformed, np.array([0, 1]))
    assert again.equals(transformed) and not changed.any()


@pytest.mark.parametrize(("defect", "message"), [
    ("label", "GT/label"), ("split", "leaked"), ("candidate", "Duplicate candidate"), ("order", "feature order"),
])
def test_prepare_rejects_bad_original_pair_contract(tmp_path, defect, message):
    pid = "2601.00100"
    row = dict(arxiv_id=pid, partition="train", citation_key="q", ref_arxiv_id="2401.00001",
               groundtruth_arxiv_id="2401.00001", label=1)
    row.update(dict.fromkeys(source_qa.FEATURES, 0.0))
    second = {**row, "ref_arxiv_id": "2401.00002", "label": 0}
    mapped_partition = "valid" if defect == "split" else "train"
    if defect == "label":
        second["label"] = 1
    if defect == "candidate":
        second = row
    source = tmp_path / "baseline.parquet"
    table = pa.Table.from_pylist([row, second])
    if defect == "order":
        table = table.select([*source_qa.META, *reversed(source_qa.FEATURES)])
    pq.write_table(table, source)
    with pytest.raises(ValueError, match=message):
        transform_partition(source, "train", {pid: {"partition": mapped_partition}},
                            tmp_path / "masked.parquet", tmp_path / "query_ledger.parquet")


def test_masking_end_to_end_cli(tmp_path):
    source, metadata, baseline = synthetic_baseline(tmp_path)
    preflight = tmp_path / "preflight.json"
    run = tmp_path / "masked_fixture"
    cmd = [sys.executable, "-B", "-m", "src.m3_matching.ml_masking"]
    paths = ["--input-dir", str(source), "--metadata-dir", str(metadata), "--baseline-run", str(baseline),
             "--policy", str(POLICY), "--report", str(preflight)]

    def invoke(*args, success=True):
        result = subprocess.run([*cmd, *args], cwd=ROOT, capture_output=True, text=True)
        assert (result.returncode == 0) == success, result.stdout + result.stderr
        return result

    unverified = tmp_path / "unverified.json"
    result = invoke("--phase", "check", *paths[:-1], str(unverified), success=False)
    assert "SHA-256 mismatch" in result.stderr or "expected split" in result.stderr
    missing = metadata / "range_1/bibtex.json"
    backup = missing.read_bytes()
    missing.unlink()
    result = invoke("--phase", "check", *paths[:-1], str(unverified), "--fixture", success=False)
    assert "failed" in result.stderr
    assert source_qa.read_json(unverified)["ranges"]["range_1"]["status"] == "FAIL"
    missing.write_bytes(backup)
    invoke("--phase", "check", *paths, "--fixture")
    invoke("--phase", "all", *paths, "--run-dir", str(run), "--fixture")
    assert source_qa.read_json(run / "audit.json")["status"] == "PASS"
    assert source_qa.read_json(run / "predictions_manifest.json")["file"]["rows"] == 595
    assert sha(run / "publication_split.csv") == sha(baseline / "publication_split.csv")
    prepared = run / "prepared/valid_pairs.parquet"
    backup = prepared.read_bytes()
    table = pq.read_table(prepared)
    column = table.schema.get_field_index("cite_count")
    pq.write_table(table.set_column(column, "cite_count", pa.array([9.0] * table.num_rows)), prepared)
    with pytest.raises(ValueError, match="Masked valid data changed"):
        snapshot(run, ("valid",))
    prepared.write_bytes(backup)
    frozen = {file: sha(file) for file in run.rglob("*") if file.is_file()}
    assert "already exists" in invoke("--phase", "prepare", *paths, "--run-dir", str(run), "--fixture", success=False).stderr
    for phase in ("train", "test", "export", "audit"):
        extra = paths if phase == "audit" else []
        invoke("--phase", phase, "--run-dir", str(run), *extra, success=False)
    assert frozen == {file: sha(file) for file in run.rglob("*") if file.is_file()}
