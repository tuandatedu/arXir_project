"""Synthetic checks for Original LR14 preparation, ranking and artifact contracts."""

from collections import Counter

import joblib
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.m3_matching.features import feature_names
from src.m3_matching.ml_original import model, outputs, prepare, source_qa

FEATURES, META = source_qa.FEATURES, source_qa.META
RANGES, PARTITIONS = source_qa.RANGES, source_qa.PARTITIONS
REFS = ("2401.00001", "2401.00002")


def pair(pid, key, ref, gt, partition="train"):
    label = int(gt == ref)
    row = dict(arxiv_id=pid, partition=partition, citation_key=key, ref_arxiv_id=ref,
               groundtruth_arxiv_id=gt, label=label)
    row.update(dict.fromkeys(FEATURES, 0.0))
    row.update(title_levenshtein=0.8 + label * 0.1, author_jaccard=0.2 + label * 0.3,
               year_exact=float(label), doi_match=float(label if key.startswith("q") else 0))
    return row


def evidence(path):
    return {"sha256": source_qa.sha(path), "size_bytes": path.stat().st_size}


def make_sources(root, defect=None):
    manifests, autos = {}, {}
    for n, ran in enumerate(source_qa.RANGES, 1):
        folder = root / f"range_{n}"
        folder.mkdir(parents=True)
        pubs = [f"2601.{n * 100 + i:05d}" for i in range(8)]
        autos[ran] = pubs[5:]
        references = [{"arxiv_id": pid, "ref_arxiv_id": ref} for pid in pubs for ref in REFS]
        rows = []
        counts = {p: Counter({"total": 0, "positive": 0, "negative": 0}) for p in PARTITIONS}
        breakdown = {src: {p: Counter() for p in PARTITIONS} for src in ("manual", "automatic")}
        queries = 0
        for idx, pid in enumerate(pubs):
            source = "manual" if idx < 5 else "automatic"
            part = "train" if idx < 6 else "valid" if idx == 6 else "test"
            gs = [(f"q{i}", REFS[0]) for i in range(20 if idx < 5 else 1)]
            gs += [("no_match", None), ("outside", "2401.00100")]
            for key, gt in gs:
                queries += 1
                breakdown[source][part]["queries_with_pairs"] += 1
                breakdown[source][part]["match"] += gt in REFS
                breakdown[source][part]["gt_outside_candidate_pool"] += gt is not None and gt not in REFS
                for ref in REFS:
                    item = pair(pid, key, ref, gt, part)
                    counts[part]["total"] += 1
                    counts[part]["positive" if item["label"] else "negative"] += 1
                    rows.append(item)
        if ran == "R1":
            if defect == "doi":
                rows[0]["doi_match"] = 2.0
            elif defect == "foreign":
                rows[1]["ref_arxiv_id"] = "2401.00003"
            elif defect == "duplicate":
                rows[1] = rows[0].copy()
        for by_partition in breakdown.values():
            for c in by_partition.values():
                for name in ("queries_with_pairs", "match", "gt_outside_candidate_pool"):
                    c.setdefault(name, 0)
        data = folder / "dataset_pairs.parquet"
        pq.write_table(pa.Table.from_pylist(rows), data, row_group_size=13)
        report, refs = folder / "dataset_report.json", folder / "references.json"
        source_qa.write_json(report, {
            "automatic_labeling_complete": True, "queries_total": queries,
            "publications_with_labels": len(pubs), "queries_with_candidate_pairs": queries,
            "queries_omitted_from_pairs": 0, "pairs": counts, "query_breakdown_by_source_and_split": breakdown,
        })
        source_qa.write_json(refs, references)
        manifests[ran] = {"pairs": evidence(data), "report": evidence(report), "reference": evidence(refs),
                          "manual_files": [{"publication": pid} for pid in pubs[:5]]}
    source_qa.write_json(root / "drive_sources.json", {"ranges": manifests})
    source_qa.write_json(root / "automatic_publications.json", autos)


@pytest.fixture
def inputs(tmp_path):
    root = tmp_path / "inputs"
    make_sources(root)
    report = tmp_path / "source_audit.json"
    result = source_qa.audit_sources(root)
    assert result["status"] == "PASS"
    source_qa.write_json(report, result)
    return root, report


@pytest.mark.parametrize(("defect", "message"), [
    ("doi", "DOI encoding"), ("foreign", "foreign reference"), ("duplicate", "duplicate reference")
])
def test_source_quality_fails_closed(tmp_path, defect, message):
    make_sources(tmp_path, defect)
    result = source_qa.audit_sources(tmp_path)
    assert result["status"] == "FAIL"
    assert message in result["ranges"]["R1"]["reason"]


def test_feature_and_hash_contract(inputs):
    root, report = inputs
    path = root / "range_1/dataset_pairs.parquet"
    table = pq.read_table(path)
    assert tuple(feature_names()) == FEATURES
    assert FEATURES[12:] == ("doi_match", "cite_count")
    bad = root / "bad.parquet"
    for features, reason in ((FEATURES[:-1], "Missing"), (FEATURES[::-1], "order")):
        pq.write_table(table.select([*META, *features]), bad)
        with pytest.raises(ValueError, match=reason):
            source_qa.assert_schema(pq.ParquetFile(bad))
    with path.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(ValueError, match="checksum or size"):
        prepare.verify_inputs(root, report)


def test_deterministic_split_provenance(inputs):
    _, report = inputs
    pubs = source_qa.read_json(report)["publications"]
    mapping, holdouts = prepare.choose_split(pubs, {"2601.00105"}, {"2601.00106"})
    assert (mapping, holdouts) == prepare.choose_split(dict(reversed(list(pubs.items()))),
                                                       {"2601.00105"}, {"2601.00106"})
    assert set(holdouts["valid"]).isdisjoint(holdouts["test"])
    for part, entries in holdouts.items():
        assert Counter((pubs[pid]["range"], pubs[pid]["source"]) for pid in entries) == {
            (ran, source): 1 for ran in RANGES for source in ("manual", "auto")}
        assert all(mapping[pid] == part for pid in entries)
    assert "2601.00106" not in holdouts["test"]


def test_original_end_to_end(inputs, tmp_path):
    root, audit_path = inputs
    history = tmp_path / "history.csv"
    history.write_text("arxiv_id,partition\n2601.00105,test\n", encoding="utf-8")
    run = tmp_path / "synthetic_original"
    prepare.prepare(root, audit_path, run, [history], 1)
    with pytest.raises(ValueError, match="already exists"):
        prepare.prepare(root, audit_path, run, [history], 1)
    prepared_ids = {}
    for part in PARTITIONS:
        partition = pq.read_table(run / "prepared" / f"{part}_pairs.parquet", columns=["arxiv_id", "partition"])
        assert set(partition["partition"].to_pylist()) == {part}
        prepared_ids[part] = set(partition["arxiv_id"].to_pylist())
    assert len(set.union(*prepared_ids.values())) == sum(map(len, prepared_ids.values()))
    with pytest.raises(FileNotFoundError):
        model.test(run)
    assert not (run / "test").exists()
    model.train(run)
    assert not (run / "test").exists()
    lock, trained = model.frozen_models(run, ("LR14", "LGBM14"))
    assert lock["primary"] == "LR14"
    assert all(m.n_features_in_ == 14 for m in trained.values())
    table = pq.read_table(run / "prepared/valid_pairs.parquet").to_pandas()
    for columns in (FEATURES[:-1], FEATURES[::-1]):
        with pytest.raises(ValueError, match="order"):
            model.evaluate_models(table[[*model.EVAL_COLUMNS[:5], *columns]], trained)
    with pytest.raises(ValueError):
        trained["LR14"].predict_proba(pd.DataFrame([[0] * 13]).to_numpy())
    model.test(run)
    with pytest.raises(ValueError, match="already opened"):
        model.test(run)
    outputs.export(run)
    outputs.audit(run, root)
    assert source_qa.read_json(run / "audit.json")["status"] == "PASS"
    metrics = source_qa.read_json(run / "test_metrics.json")
    for method in prepare.METHODS:
        stats = metrics["by_method"][method]
        assert (stats["matching_queries"], stats["gt_null_queries"], stats["known_gt_outside_pool"]) == (105, 10, 10)
        assert "mrr_at_5" in stats
    predictions = pq.read_table(run / "predictions/predictions.parquet")
    assert predictions.schema.equals(outputs.SCHEMA)
    assert predictions["cand_3"].null_count == predictions.num_rows
    assert predictions.num_rows == 595
    joblib_path = run / "models/lr14_model.joblib"
    artifact = joblib.load(joblib_path)
    assert artifact["features"] == list(FEATURES)
    locked_files = {p: source_qa.sha(p) for p in run.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="overwrite Original models"):
        model.train(run)
    with pytest.raises(ValueError, match="overwrite Original predictions"):
        outputs.export(run)
    with pytest.raises(ValueError, match="overwrite Original audit"):
        outputs.audit(run, root)
    assert {p: source_qa.sha(p) for p in run.rglob("*") if p.is_file()} == locked_files
