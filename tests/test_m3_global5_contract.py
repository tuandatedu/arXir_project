"""Small, isolated tests. Never load the real multi-million-pair data or Test labels to fit."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.m3_global5_v2.M3_GLOBAL5_TRAIN_VALIDATE_V2 import FEATURES, evaluate_models

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/m3_global5_v2"
RESULTS = ROOT / "results/m3_global5"


class DummyBinaryModel:
    classes_ = np.array([0, 1])

    def predict_proba(self, X):
        x = np.asarray(X)[:, 0].astype(float)
        return np.column_stack((1.0 - x, x))


def row(q, ref, score, gt=None):
    d = {f: 0.0 for f in FEATURES}
    d.update({
        "arxiv_id": "paper_a", "citation_key": q,
        "ref_arxiv_id": ref, "groundtruth_arxiv_id": gt,
        "label": int(gt is not None and gt == ref),
        "title_levenshtein": score,
    })
    return d


def models():
    m = DummyBinaryModel()
    return {"LR13": m, "LGBM13": m}


def test_fixed_feature_contract():
    assert len(FEATURES) == 13
    assert "doi_match" not in FEATURES
    assert len(FEATURES) == len(set(FEATURES))


def test_positive_and_null_query_mrr_and_stable_ties():
    data = [
        row("q1", "r0", 0.2, gt="r1"),
        row("q1", "r1", 0.9, gt="r1"),
        row("q2", "z", 0.5),
        row("q2", "a", 0.5),
    ]
    metrics, queries, tops, disagreement = evaluate_models(pd.DataFrame(data), models())
    for m in ("B1", "B2", "LR13", "LGBM13"):
        assert metrics[m]["queries"] == 2
        assert metrics[m]["positive_queries"] == 1
        assert metrics[m]["gt_null_queries"] == 1
        assert metrics[m]["mrr_at_5_all"] == pytest.approx(0.5)
        assert metrics[m]["mrr_at_5_positive_only"] == pytest.approx(1.0)
        assert [x["ref_arxiv_id"] for x in tops if x["method"] == m and x["citation_key"] == "q2"] == ["z", "a"]
    assert disagreement == 0
    assert len(queries) == 2


def test_known_gt_absent_is_not_null():
    metrics, queries, _, _ = evaluate_models(pd.DataFrame([
        row("absent", "r0", 0.6, gt="elsewhere"),
        row("absent", "r1", 0.8, gt="elsewhere"),
    ]), models())
    assert metrics["LR13"]["known_gt_outside_pool"] == 1
    assert metrics["LR13"]["gt_null_queries"] == 0
    assert queries[0]["groundtruth_arxiv_id"] == "elsewhere"
    assert metrics["LR13"]["mrr_at_5_all"] == 0.0


def test_inconsistent_pair_labels_are_rejected():
    data = [row("q", "r0", 0.2, gt="r1"), row("q", "r1", 0.9, gt="r1")]
    data[0]["label"] = 1
    with pytest.raises(ValueError, match="Invalid label|Wrong pair labels"):
        evaluate_models(pd.DataFrame(data), models())


def test_minimal_v1_evidence_documents_previous_test_exposure():
    lock = json.loads((RESULTS / "global5_pretest_model_lock.json").read_text(encoding="utf-8"))
    test = json.loads((RESULTS / "global5_test_metrics.json").read_text(encoding="utf-8"))
    split = json.loads((CONFIG / "global5_split_manifest_v2.json").read_text(encoding="utf-8"))
    assert lock["status"] == test["status"] == "PASS"
    assert lock["primary"] == test["primary"] == "LR13"
    assert lock["features"] == FEATURES
    assert lock["test_was_not_opened"] is True
    assert test["test_decision_tuning"] is False
    seen = {x["publication"] for x in test["per_source_publication"].values()}
    assert seen == set(split["global_holdouts"]["test"])
