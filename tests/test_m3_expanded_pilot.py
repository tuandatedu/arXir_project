"""Small contract checks for the additive Validation-only pilot."""

import json

import numpy as np
import pandas as pd
import pytest

from src.m3_matching.ml_expanded.candidates import expanded_pool, publication_rows
from src.m3_matching.ml_expanded import heldout, pilot
from src.m3_matching.ml_expanded.pilot import FEATURES, POLICY, check_source, metrics, rank_query, score

PID = "2601.12345"
ARXIV = "2401.12345"


def ref(s2, **values):
    return {"arxiv_id": PID, "ref_s2_id": s2 * 40, "ref_title": "Base reference title",
            "ref_authors": ["Ada Lovelace"], "year": 2024, **values}


def alias_policy():
    return json.loads(POLICY.read_text(encoding="utf-8"))["alias_policy"]


def test_seek_only_selected_publications(tmp_path):
    path = tmp_path / "references.json"
    expected = {PID: [ref("1"), ref("3", external_ids={"DOI": "10.1234/a"})]}
    path.write_text(json.dumps([expected[PID][0], ref("2", arxiv_id="2601.99999"), expected[PID][1]], indent=2),
                    encoding="utf-8")
    assert publication_rows(path, {PID}) == expected
    with pytest.raises(ValueError, match="Missing requested publication"):
        publication_rows(path, {"2601.00002"})
    with pytest.raises(ValueError, match="size/mtime"):
        check_source(path, {"bytes": 0, "mtime_ns": 0})


def test_quarantine_aliases_and_keep_original_pool():
    original = ref("1", ref_arxiv_id=ARXIV, ref_doi="10.1234/original")
    clean = ref("2", ref_title="An independent statistical analysis")
    pool, counts, _ = expanded_pool(PID, [original], [
        original, ref("1", ref_title="Alternate title"), clean, clean,
        ref("3", ref_doi="10.1234/original"),
        ref("4", external_ids={"ArXiv": "2401.99999"}),
        ref("5"),
        ref("6", ref_title="Base reference titles"),
        ref("7", ref_title="Shared DOI A", ref_doi="10.1234/same"),
        ref("8", ref_title="Shared DOI B", ref_doi="10.1234/same"),
    ], [ARXIV], alias_policy())
    assert list(pool) == ["s2:" + "2" * 40]
    assert not pool["s2:" + "2" * 40]["ref_arxiv_id_norm"]
    assert counts["known_s2_arxiv_alias"] == counts["possible_arxiv_doi_alias"] == 1
    assert counts["possible_exact_title_alias"] == counts["possible_near_title_alias"] == 1
    assert counts["raw_arxiv_claim"] == counts["ambiguous_s2_doi"] == 2
    assert counts["duplicate_s2_collapsed"] == 1


def test_missing_or_foreign_original_is_blocked():
    original = ref("a", ref_arxiv_id=ARXIV)
    with pytest.raises(ValueError, match="different citing publication"):
        expanded_pool(PID, [original], [ref("b", arxiv_id="2601.99999")], [ARXIV], alias_policy())
    with pytest.raises(ValueError, match="differ from frozen"):
        expanded_pool(PID, [original], [original], ["2401.01234"], alias_policy())
    with pytest.raises(ValueError, match="Cannot reconcile"):
        expanded_pool(PID, [original], [ref("b")], [ARXIV], alias_policy())


def test_ties_preserve_arxiv_order_and_unverified_label():
    ids = ["arxiv:2401.11111", "arxiv:2401.22222", "s2:" + "0" * 40, "s2:" + "1" * 40]
    labels = [0, 1, None, None]
    base, order, base_rank, expanded_rank, s2_ahead = rank_query(ids, labels, np.array([0.5, 0.5, 0.5, 0.6]))
    assert base.tolist() == [0, 1] and order.tolist() == [3, 0, 1, 2]
    assert (base_rank, expanded_rank, s2_ahead) == (2, 3, 1)
    with pytest.raises(ValueError, match="labels or candidate namespace"):
        rank_query(ids, [0, 1, 0, None], np.ones(4))


def test_metrics_preserve_the_positive_denominator():
    rows = [dict(method=method, label_source=source, arxiv_id=pid, base_rank=1, expanded_rank=rank)
            for method in ("B1", "B2", "LR14", "LGBM14")
            for source, pid, rank in (("manual", "p1", 2), ("auto", "p2", 6))]
    summary = metrics(rows)["LR14"]
    assert summary["all"]["expanded"] == {"mrr_at_5": 0.25, "hit_at_1": 0.0, "hit_at_5": 0.5}
    assert summary["publication_macro"]["expanded"]["mrr_at_5"] == 0.25
    assert summary["all"]["rank_shift"]["worsened"] == 2


def test_rejects_wrong_feature_order_without_loading_models():
    with pytest.raises(ValueError, match="column order"):
        score(pd.DataFrame([[0.0] * len(FEATURES)], columns=FEATURES[::-1]), {})


def test_test_seal_refuses_reentry(tmp_path, monkeypatch):
    out = tmp_path / "one_shot"
    heldout.seal(out, {"status": "PASS"})
    lock = (out / "protocol_lock.json").read_bytes()
    assert heldout.read_json(out / "test_opened.json")["protocol_lock_sha256"] == heldout.sha(out / "protocol_lock.json")
    monkeypatch.setattr(heldout, "OUT", out)
    with pytest.raises(ValueError, match="already exists"):
        heldout.run()
    assert (out / "protocol_lock.json").read_bytes() == lock


def test_test_scope_requires_a_saved_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "verified_gate", lambda *_: {})
    with pytest.raises(ValueError, match="locked baseline"):
        pilot.frozen_inputs(tmp_path, tmp_path, {}, part="test")
