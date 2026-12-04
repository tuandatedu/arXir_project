"""Synthetic tests for Validation-only P1/P2 cross-inference."""

import csv

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from scripts import m3_p1_on_p2_masked_validation as cross
from src.m3_matching.ml_masking.masking import GROUPS, assignment, verify_policy
from src.m3_matching.ml_masking.prepare import QUERY_SCHEMA, masked_batch
from src.m3_matching.ml_original.source_qa import FEATURES, META, write_json


PID = "2601.00001"
REFS = ("2401.00002", "2401.00001")


@pytest.fixture
def validation():
    keys = {assignment(PID, str(n)): str(n) for n in range(32)}
    rows, ledger, groups = [], [], []
    for group, gt in ((None, REFS[1]), ("title", REFS[1]), ("authors", None)):
        key = keys[group]
        ledger.append({"arxiv_id": PID, "citation_key": key, "mask_group": group,
                       "feature_changed": group == "title", "groundtruth_arxiv_id": gt,
                       "positive": int(gt is not None)})
        for ref in REFS:
            row = dict(arxiv_id=PID, partition="valid", citation_key=key, ref_arxiv_id=ref,
                       groundtruth_arxiv_id=gt, label=int(ref == gt))
            row.update(dict.fromkeys(FEATURES, 0.0))
            row.update(title_levenshtein=0.5, title_len_diff_ratio=0.5)
            rows.append(row)
            groups.append(GROUPS.index(group) + 1 if group else 0)
    batch = pa.RecordBatch.from_pylist(rows)
    masked, _ = masked_batch(batch, np.array(groups))
    return pa.Table.from_batches([batch]), pa.Table.from_batches([masked]), pa.Table.from_pylist(ledger, schema=QUERY_SCHEMA)


class TiedScores:
    def predict_proba(self, features):
        return np.full((len(features), 2), 0.5)


def test_masked_inference_ties_null_and_no_effect(tmp_path, validation):
    original, masked, ledger = validation
    mask = cross.compare_mask(original, masked, ledger)
    models = dict.fromkeys(cross.MODELS, TiedScores())
    reference = tmp_path / "original"
    reference.mkdir()
    cross.run_inference(original, models, reference)
    cross.run_inference(masked, models, tmp_path)
    a, a_ranks, _ = cross.read_cross(reference)
    b, b_ranks, _ = cross.read_cross(tmp_path)
    frame = dict(tuple(masked.to_pandas().groupby(["arxiv_id", "citation_key"])))
    cross.check_comparable((a, b), mask, frame)
    cross.validate_top5(b, b_ranks, frame, cross.MODELS)
    assert all([ref for ref, _ in ranked] == list(REFS) for ranked in b_ranks.values())
    groups = cross.group_queries(mask, {PID: {"label_source": "manual"}})
    proof = cross.check_no_effect(a, b, a_ranks, b_ranks, groups)
    assert proof["unselected"]["LR14"]["rank_or_rr_mismatches"] == 0
    assert proof["selected_but_no_effect"]["queries"] == 1
    summary = cross.compare({"A": a, "B": b, "C": b}, groups["all"])["LR14"]["B"]
    assert (summary["matching_queries"], summary["gt_null_queries"], summary["mrr_at_5"]) == (2, 1, 0.5)
    combined = tmp_path / cross.COMPARISON_CSV
    cross.write_comparison(combined, {"A": a, "B": b, "C": b},
                           {"A": a_ranks, "B": b_ranks, "C": b_ranks}, mask,
                           {PID: {"label_source": "manual"}})
    with combined.open(encoding="utf-8", newline="") as stream:
        records = list(csv.DictReader(stream))
    assert len(records) == 3
    assert {r["B_LR14_rr_at_5"] for r in records} == {"", "0.5"}
    assert all(r["A_LGBM14_top1_arxiv_id"] == r["C_LGBM14_top1_arxiv_id"] == REFS[0] for r in records)
    unchanged = groups["unselected"][0]
    b[unchanged]["LR14_rank"] = 1
    with pytest.raises(ValueError, match="No-effect invariant"):
        cross.check_no_effect(a, b, a_ranks, b_ranks, groups)


@pytest.mark.parametrize(("case", "message"), [
    ("gt", "GT"), ("keys", "keys"), ("label", "label"), ("order", "order"),
])
def test_incomparable_pairs_stop(validation, case, message):
    original, masked, ledger = validation
    rows = masked.to_pylist()
    if case == "gt":
        rows[0]["groundtruth_arxiv_id"] = "2401.00009"
    elif case == "keys":
        rows[0]["citation_key"] = "new"
    elif case == "label":
        rows[0]["label"] = 1
    else:
        rows[:2] = reversed(rows[:2])
    with pytest.raises(ValueError, match=message):
        cross.compare_mask(original, pa.Table.from_pylist(rows), ledger)


@pytest.mark.parametrize("case", ["key", "flag", "group", "gt", "feature"])
def test_mask_ledger_and_missing_features_stop(validation, case):
    original, masked, ledger = validation
    rows = ledger.to_pylist()
    if case == "key":
        rows[0]["citation_key"] = "unexpected"
    elif case == "flag":
        rows[0]["feature_changed"] = True
    elif case == "group":
        rows[0]["mask_group"] = "doi"
    elif case == "gt":
        rows[0]["groundtruth_arxiv_id"] = "2401.00009"
    else:
        i = masked.schema.get_field_index("cite_count")
        masked = masked.set_column(i, "cite_count", pa.array([1.0] * masked.num_rows))
    ledger = pa.Table.from_pylist(rows, schema=QUERY_SCHEMA)
    if case == "gt":
        by_key = cross.compare_mask(original, masked, ledger)
        frame = dict(tuple(masked.to_pandas().groupby(["arxiv_id", "citation_key"])))
        with pytest.raises(ValueError, match="ledger GT"):
            cross.check_comparable((by_key,), by_key, frame)
    else:
        with pytest.raises(ValueError, match="ledger|Mask replay"):
            cross.compare_mask(original, masked, ledger)


def test_feature_order_and_validation_only(tmp_path, validation):
    original, _, _ = validation
    target = tmp_path / "valid_pairs.parquet"
    pq.write_table(original.select([*META, *reversed(FEATURES)]), target)
    with pytest.raises(ValueError, match="feature order"):
        cross.read_pairs(target)
    i = original.schema.get_field_index("partition")
    pq.write_table(original.set_column(i, "partition", pa.array(["test"] * original.num_rows)), target)
    with pytest.raises(ValueError, match="exclusively Validation"):
        cross.read_pairs(target)


@pytest.mark.parametrize("file", ["prepared/test_pairs.parquet", "test/anything.csv",
                                  "test_metrics.json", "predictions/predictions.parquet"])
def test_input_allowlist(tmp_path, file):
    with pytest.raises(ValueError, match="outside Validation allowlist"):
        cross.input_path(tmp_path, file)


def test_output_prevents_overwriting_frozen_or_existing(tmp_path):
    p1, p2, output = (tmp_path / name for name in ("p1", "p2", "output"))
    output.mkdir()
    with pytest.raises(ValueError, match="already exists"):
        cross.execute(p1, p2, output)
    with pytest.raises(ValueError, match="inside a frozen run"):
        cross.execute(p1, p2, p2 / "test" / "next")
    assert not p2.exists()


def test_policy_split_and_lock_hash_guard(tmp_path):
    p1, p2 = tmp_path / "p1", tmp_path / "p2"
    keys = {side: {"publication_split.csv": {"sha256": cross.SPLIT_SHA}, "model_lock.json": {"sha256": digest}}
            for side, digest in cross.PINNED.items()}
    keys["original"]["publication_split.csv"]["sha256"] = "invalid split"
    with pytest.raises(ValueError, match="publication_split.csv"):
        cross.confirm_inputs(p1, p2, keys)
    keys["original"]["model_lock.json"]["sha256"] = "invalid lock"
    with pytest.raises(ValueError, match="model_lock.json"):
        cross.confirm_inputs(p1, p2, keys)
    policy = tmp_path / "masking_policy.json"
    write_json(policy, {"scenario": "mixed_single_field_50pct", "seed": 99})
    with pytest.raises(ValueError, match="Unexpected masking policy"):
        verify_policy(policy)


def test_frozen_loader_rejects_model_hash_before_deserialization(tmp_path):
    model = tmp_path / "models/lr14_model.joblib"
    model.parent.mkdir()
    model.write_bytes(b"not a joblib")
    prepared = tmp_path / "prepared_manifest.json"
    write_json(prepared, {})
    write_json(tmp_path / "model_lock.json", {
        "status": "PASS", "protocol": cross.ORIGINAL_PROTOCOL, "run_id": tmp_path.name, "primary": "LR14",
        "features": list(FEATURES), "test_was_not_opened": True,
        "prepared_manifest_sha256": cross.sha(prepared),
        "models": {"LR14": {"path": model.relative_to(tmp_path).as_posix(), "sha256": "incorrect"}},
    })
    with pytest.raises(ValueError, match="artifact does not match lock"):
        cross.frozen_models(tmp_path, ("LR14",))
