"""Synthetic coverage for the lecturer's official MRR@5 contract."""

import csv
import json
from collections import Counter
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.m3_matching.ml import train_validate as v2
from src.m3_matching.ml_v3 import evaluate_export, train_validate as v3
from src.m3_matching.ml_v3.verify_metrics import verify_metrics
from src.m3_matching.mrr_metrics import query_columns, summarize_holdouts


class DummyModel:
    classes_ = [0, 1]

    def predict_proba(self, matrix):
        score = np.asarray(matrix)[:, 0]
        return np.column_stack([1 - score, score])


MODELS = {method: DummyModel() for method in ("LR13", "LGBM13")}
METHODS = v3.METHODS


def pair(pid, key, ref, score, gt):
    return {**dict.fromkeys(v3.FEATURES, 0.0),
            "arxiv_id": pid, "citation_key": key, "ref_arxiv_id": ref,
            "groundtruth_arxiv_id": gt, "label": int(gt == ref),
            "title_levenshtein": score}


def ranked_query(pid, key, rank):
    return [pair(pid, key, f"ref_{i}", 1 - i / 10, f"ref_{rank}")
            for i in range(1, rank + 1)]


@pytest.mark.parametrize("evaluate", [v2.evaluate_models, v3.evaluate_models])
def test_matching_query_denominator(evaluate):
    pairs = (ranked_query("p", "first", 1) + ranked_query("p", "second", 2)
             + [pair("p", "no_match", "r", 0.8, None),
                pair("p", "unknown", "r", 0.9, None),
                pair("p", "outside", "r", 0.9, "not_in_pool")])
    metrics, queries, _, _ = evaluate(pd.DataFrame(pairs), MODELS)
    rows = {row["citation_key"]: row for row in queries}
    for method, score in metrics.items():
        assert score == {
            "queries": 5, "matching_queries": 2, "gt_null_queries": 2,
            "known_gt_outside_pool": 1, "mrr_at_5": 0.75, "hit_at_1_positive_only": 0.5,
        }
        assert rows["first"][f"{method}_rr_at_5"] == 1
        assert rows["second"][f"{method}_rr_at_5"] == 0.5
        for key in ("no_match", "unknown", "outside"):
            assert rows[key][f"{method}_rr_at_5"] is None


@pytest.mark.parametrize("evaluate", [v2.evaluate_models, v3.evaluate_models])
def test_match_below_top_five_stays_in_denominator(evaluate):
    rows = ranked_query("p", "first", 1) + ranked_query("p", "sixth", 6)
    metrics, queries, _, _ = evaluate(pd.DataFrame(rows), MODELS)
    for method in METHODS:
        assert queries[1][f"{method}_rank"] == 6
        assert queries[1][f"{method}_rr_at_5"] == 0.0
        assert metrics[method]["matching_queries"] == 2
        assert metrics[method]["mrr_at_5"] == 0.5


@pytest.mark.parametrize("evaluate", [v2.evaluate_models, v3.evaluate_models])
@pytest.mark.parametrize("pairs", [[], [pair("p", "unknown", "r", 0.8, None)]])
def test_empty_eligibility_serializes_null(evaluate, pairs):
    metrics, _, _, _ = evaluate(pd.DataFrame(pairs), MODELS)
    for method in METHODS:
        assert metrics[method]["matching_queries"] == 0
        assert metrics[method]["mrr_at_5"] is None
    assert '"mrr_at_5": null' in json.dumps(metrics, allow_nan=False)


@pytest.mark.parametrize("evaluate", [v2.evaluate_models, v3.evaluate_models])
@pytest.mark.parametrize("index,changes,message", [
    (1, {"ref_arxiv_id": "ref_1"}, "duplicate ref"),
    (0, {"label": 1}, "Invalid label"),
    (1, {"label": 0}, "Wrong pair labels"),
    (0, {"groundtruth_arxiv_id": None}, "GT mismatch"),
    (0, {"groundtruth_arxiv_id": "other"}, "GT mismatch"),
    (0, {"label": 0.5}, "Invalid label"),
])
def test_inconsistent_or_ambiguous_pairs_rejected(evaluate, index, changes, message):
    rows = ranked_query("p", "first", 2)
    rows[index].update(changes)
    with pytest.raises(ValueError, match=message):
        evaluate(pd.DataFrame(rows), MODELS)


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


@pytest.mark.parametrize("auto_matches", [True, False])
def test_k5_source_publication_macro_and_verifier(tmp_path, capsys, auto_matches):
    ids = [f"{source}_{i}" for source in ("manual", "auto") for i in range(5)]
    tests = [pair(pid, "unmatched", "r", 0.7, None) for pid in ids]
    for i in range(3):
        tests.extend(ranked_query("manual_0", f"m{i}", 1))
    tests.extend(ranked_query("manual_1", "m6", 6))
    if auto_matches:
        tests.extend(ranked_query("auto_0", "a2", 2))
    validation = ranked_query("valid_0", "v1", 1) + [pair("valid_0", "unknown", "r", 0.5, None)]
    all_queries = Counter(pid for pid, _ in {(row["arxiv_id"], row["citation_key"])
                                             for row in tests + validation})
    split_rows = [
        {"arxiv_id": pid, "partition": "test", "label_source": pid.split("_")[0],
         "labeled_queries": all_queries[pid]} for pid in ids
    ] + [{"arxiv_id": "valid_0", "partition": "valid", "label_source": "manual",
          "labeled_queries": all_queries["valid_0"]}]
    manifest = {"global_holdouts": {"test": ids, "valid": ["valid_0"]}, "holdout_k": 5}
    split_path = tmp_path / "split.csv"
    write_csv(split_path, list(split_rows[0]), split_rows)
    model_dir, test_dir = tmp_path / "models", tmp_path / "test"
    model_dir.mkdir()
    pd.DataFrame(tests).to_parquet(tmp_path / "test_pairs.parquet", index=False)

    valid_metrics, valid_rows, _, _ = v3.evaluate_models(pd.DataFrame(validation), MODELS)
    write_csv(model_dir / "validation_query_metrics.csv", query_columns(METHODS), valid_rows)
    (model_dir / "global5_pretest_model_lock.json").write_text(
        json.dumps({"validation": valid_metrics}), encoding="utf-8")
    args = SimpleNamespace(prepared_dir=tmp_path, split=split_path, out_dir=test_dir)
    evaluate_export.test_eval(args, {"partition": {"test": {"sha256": "synthetic"}}},
                              {"protocol": "synthetic"}, manifest, MODELS)

    report_path = test_dir / "global5_test_metrics.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    groups = report["per_source_publication"]
    assert report["by_method"]["LR13"]["mrr_at_5"] == (0.7 if auto_matches else 0.75)
    assert groups["manual"]["mrr_at_5"]["LR13"] == 0.75
    assert groups["manual"]["publication_macro_mrr_at_5"]["LR13"] == 0.5
    assert groups["manual"]["publications"][2]["mrr_at_5"]["LR13"] is None
    assert groups["auto"]["mrr_at_5"]["LR13"] == (0.5 if auto_matches else None)
    assert report["test_publication_macro_mrr_at_5"]["LR13"] == 0.5
    log = capsys.readouterr().out
    assert "MRR@5(LR13)=0.750000" in log
    if not auto_matches:
        assert "MRR@5(LR13)=N/A" in log
    verify_metrics(model_dir, test_dir, split_path, manifest)

    report["by_method"]["LR13"]["mrr_at_5"] = 0.1
    report_path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="Test by method"):
        verify_metrics(model_dir, test_dir, split_path, manifest)


@pytest.mark.parametrize("ids", [["a"], ["a", "a"], ["a", "b", "c"]])
def test_publication_macro_rejects_invalid_holdout_membership(ids):
    with pytest.raises(ValueError, match="membership"):
        summarize_holdouts([], METHODS, ids, {}, 1)


def test_publication_macro_is_null_when_no_publication_has_a_match():
    pairs = [pair("m", "unmatched", "r", 0.8, None), pair("a", "outside", "r", 0.7, "elsewhere")]
    _, rows, _, _ = v3.evaluate_models(pd.DataFrame(pairs), MODELS)
    split = {"m": {"label_source": "manual", "labeled_queries": 1},
             "a": {"label_source": "auto", "labeled_queries": 1}}
    groups, macro = summarize_holdouts(rows, METHODS, ["m", "a"], split, 1)
    assert all(value is None for value in macro.values())
    assert all(group["mrr_at_5"]["LR13"] is None for group in groups.values())
