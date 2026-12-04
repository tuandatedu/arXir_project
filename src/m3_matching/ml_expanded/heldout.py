"""One-shot PL3 Test on the frozen PL1 arXiv-positive cohort."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from fractions import Fraction
import argparse
import csv
import math
import time

from src.m3_matching.ml_original.model import csv_report, frozen_models, memory_state
from src.m3_matching.ml_original.prepare import METHODS
from src.m3_matching.ml_original.source_qa import read_json, require, sha, write_json

from .candidates import canonical_arxiv, clean_candidate, expanded_pool, publication_rows, s2_id
from .pilot import (
    GATE_A, MODELS, ORIGINAL, POLICY, QUERY_FIELDS, ROOT, TOP_FIELDS, candidate_inputs,
    check_source, evaluate, frozen_inputs, make_vectors, metrics, read_cohort, score, verified_gate,
)

TEST_POLICY = POLICY.with_name("test_protocol.json")
OUT = ROOT / "outputs/m3_ml_expanded/test_r1_20261204_01"
VALID_RUN = OUT.with_name("pilot_valid_20261204_01")
ALIAS_FIELDS = ("arxiv_id", "candidate_id", "decision", "rows")


def review_aliases(gate, policy, valid):
    path = VALID_RUN / "alias_decisions.csv"
    require(sha(path) == valid["sha256"][path.name], "Pilot alias CSV checksum mismatch")
    with path.open(encoding="utf-8", newline="") as stream:
        aliases = [row for row in csv.DictReader(stream) if row["decision"] == "possible_exact_title_alias"]
    require(len(aliases) == 3 and len({(r["arxiv_id"], r["candidate_id"]) for r in aliases}) == 3
            and all(row["rows"] == "1" for row in aliases), "Expected exactly three saved single-row title aliases")
    pubs_by_range = {"R1": {"2610.01282"}, "R2": {"2604.16183"}}
    require({row["arxiv_id"] for row in aliases} == set().union(*pubs_by_range.values()), "Unexpected pilot alias scope")
    results = []
    for ran, pubs in pubs_by_range.items():
        sources = {}
        for role in ("arxiv_pool", "semantic_scholar_raw"):
            item = next(x for x in gate["input_fingerprints"] if x["range"] == ran and x["role"] == role)
            src = ROOT / item["path"]
            check_source(src, item)
            sources[role] = publication_rows(src, pubs)
        for pid in pubs:
            official = sources["arxiv_pool"][pid]
            raw = sources["semantic_scholar_raw"][pid]
            ids = {canonical_arxiv(row["ref_arxiv_id"]) for row in official}
            _, _, decisions = expanded_pool(pid, official, raw, ids, policy["alias_policy"])
            for alias in (row for row in aliases if row["arxiv_id"] == pid):
                matches = [row for row in decisions if all(str(row[k]) == alias[k] for k in ALIAS_FIELDS)]
                require(len(matches) == 1, "Saved alias cannot be reproduced by the unchanged policy")
                target = [row for row in raw if s2_id(row) == alias["candidate_id"][3:]]
                require(len(target) == 1, "Pilot alias candidate is untraceable")
                title = clean_candidate(target[0])["title_norm"]
                arxiv_peers = {f"arxiv:{canonical_arxiv(r['ref_arxiv_id'])}" for r in official
                               if clean_candidate(r)["title_norm"] == title}
                s2_peers = {f"s2:{s2_id(r)}" for r in raw if s2_id(r)
                            and s2_id(r) != alias["candidate_id"][3:] and clean_candidate(r)["title_norm"] == title}
                require(arxiv_peers or s2_peers, "No matching normalized title for pilot alias")
                results.append({**alias, "matching_title_ids": sorted(arxiv_peers | s2_peers)})
    return results


def seal(out, decision):
    require(not out.exists() and not out.is_symlink(), f"Test run already exists: {out}")
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "protocol_lock.json", decision)
    write_json(out / "test_opened.json", {"protocol_lock_sha256": sha(out / "protocol_lock.json"),
                                         "opened_at_utc": datetime.now(timezone.utc).isoformat()})


def code_checksums():
    return {path.name: sha(path) for path in sorted((ROOT / "src/m3_matching/ml_expanded").glob("*.py"))}


def audit_outputs(out, summary, oracles):
    with (out / "test_query_metrics.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    with (out / "test_top5.csv").open(encoding="utf-8", newline="") as stream:
        top = list(csv.DictReader(stream))
    key = lambda r: (r["method"], r["arxiv_id"], r["citation_key"])
    by_key = {key(row): row for row in rows}
    require(len(rows) == len(by_key) == 245 * len(METHODS) and metrics(rows) == summary,
            "Saved Test query metrics differ")
    groups = defaultdict(list)
    for row in top:
        groups[key(row)].append(row)
    require(set(groups) == set(by_key), "Test Top-5 queries differ")
    for identity, group in groups.items():
        row = by_key[identity]
        require(int(row["expanded_rank"]) - int(row["base_rank"]) == int(row["s2_above_gt"]) >= 0,
                "Invalid Test rank shift")
        require(len(group) == min(5, int(row["arxiv_count"]) + int(row["s2_count"]))
                and list(range(1, len(group) + 1)) == [int(x["rank"]) for x in group]
                and len({x["candidate_id"] for x in group}) == len(group), "Invalid Test Top-5 order or uniqueness")
        require(all((x["candidate_id"].startswith("s2:") and not x["label"] and x["label_status"] == "unverified")
                    or (x["candidate_id"].startswith("arxiv:") and x["label_status"] == "frozen_arxiv"
                        and int(x["label"]) == int(x["candidate_id"] == f"arxiv:{row['groundtruth_arxiv_id']}"))
                    for x in group), "Unknown S2 label or frozen arXiv label differs")
        rank = int(row["expanded_rank"])
        require(next((int(x["rank"]) for x in group if x["label"] == "1"), None) == (rank if rank <= 5 else None),
                "Top-5 positive differs from full candidate rank")
    for method, report in summary.items():
        group = [row for row in rows if row["method"] == method]
        for side in ("base", "expanded"):
            for scope in ("all", "manual", "auto"):
                ranks = [int(r[f"{side}_rank"]) for r in group if scope == "all" or r["label_source"] == scope]
                exact = sum((Fraction(1, rank) for rank in ranks if rank <= 5), Fraction(0)) / len(ranks)
                require(math.isclose(report[scope][side]["mrr_at_5"], float(exact), abs_tol=1e-15, rel_tol=0),
                        "Independent Test MRR verification failed")
        require(report["all"]["base"]["mrr_at_5"] == oracles[method]["mrr_at_5"], "Original Test MRR changed")
    return {"status": "PASS", "query_metric_rows": len(rows), "top5_rows": len(top),
            "s2_unverified_top5_rows": sum(x["label_status"] == "unverified" for x in top)}


def run():
    start = time.perf_counter()
    require(not OUT.exists() and not OUT.is_symlink(), f"Test run already exists: {OUT}")
    test_policy = read_json(TEST_POLICY)
    require((test_policy["protocol"], test_policy["partition"], test_policy["query_count"], test_policy["sources"])
            == ("M3_EXPANDED_FIXED_ARXIV_GT_TEST_V1", "test", 245, {"manual": 150, "auto": 95}),
            "Unexpected one-shot Test contract")
    require(sha(POLICY) == test_policy["validation_protocol_sha256"], "Validation protocol changed")
    policy = read_json(POLICY)
    gate = verified_gate(GATE_A, policy)
    require(sha(VALID_RUN / "report.json") == test_policy["validation_report_sha256"], "Pilot report checksum mismatch")
    valid = read_json(VALID_RUN / "report.json")
    require(valid["status"] == "PASS" and valid["protocol"] == policy
            and valid["protocol_sha256"] == test_policy["validation_protocol_sha256"], "Pilot was not locked with this policy")
    audit = read_json(VALID_RUN / "audit.json")
    require(audit["status"] == "PASS" and audit["report_sha256"] == test_policy["validation_report_sha256"],
            "Pilot audit did not PASS")
    aliases = review_aliases(gate, policy, valid)
    require(sha(ORIGINAL / "model_lock.json") == policy["p1_model_lock_sha256"]
            and sha(ORIGINAL / "publication_split.csv") == policy["split_sha256"], "Original model lock or split differs")
    lock, models = frozen_models(ORIGINAL, MODELS)
    report_path = ORIGINAL / "test_metrics.json"
    require(sha(report_path) == test_policy["original_test_report_sha256"], "Original saved Test report differs")
    saved = read_json(report_path)
    require(saved["status"] == "PASS" and saved["model_lock_sha256"] == policy["p1_model_lock_sha256"]
            and saved["test_tuning"] is False, "Original saved Test provenance differs")
    decision = {
        "status": "PASS", "test_protocol": test_policy, "test_protocol_sha256": sha(TEST_POLICY),
        "unchanged_alias_policy": policy["alias_policy"], "split_sha256": policy["split_sha256"],
        "p1_model_lock_sha256": policy["p1_model_lock_sha256"], "p1_models": lock["models"],
        "gate_a_sha256": policy["gate_a_sha256"], "pilot_alias_review": aliases, "pl3_code_sha256": code_checksums(),
    }
    seal(OUT, decision)
    # From this point, any exception consumes the run. No Test pairs were opened above.
    gate, verified, mapping, proof = frozen_inputs(ORIGINAL, GATE_A, policy, part="test", saved_test=saved)
    require(verified == lock, "Original lock changed after protocol freeze")
    cohort, arxiv_ids, top5 = read_cohort(ORIGINAL, lock, mapping, test_policy, part="test", saved_test=saved)
    keep, counts, alias_rows, bibs, sources = candidate_inputs(gate, policy, mapping, arxiv_ids)
    matrix, queries, additions = make_vectors(cohort, keep, bibs, mapping, gate, part="test")
    start_score = time.perf_counter()
    rows, top = evaluate(score(matrix, models), queries, mapping, top5)
    summary = metrics(rows)
    scoring_seconds = time.perf_counter() - start_score
    for info in sources:
        check_source(ROOT / info["path"], info)
    for name, expected in proof.items():
        path = ORIGINAL / name
        require(path.stat().st_mtime_ns == expected["mtime_ns"] and sha(path) == expected["sha256"],
                "Frozen Original Test input changed")
    require(sha(POLICY) == test_policy["validation_protocol_sha256"]
            and sha(TEST_POLICY) == decision["test_protocol_sha256"]
            and sha(report_path) == test_policy["original_test_report_sha256"]
            and code_checksums() == decision["pl3_code_sha256"], "Protocol, code or saved Test changed")
    csv_report(OUT / "test_query_metrics.csv", QUERY_FIELDS, rows)
    csv_report(OUT / "test_top5.csv", TOP_FIELDS, top)
    csv_report(OUT / "alias_decisions.csv", ALIAS_FIELDS, alias_rows)
    audit = audit_outputs(OUT, summary, saved["by_method"])
    write_json(OUT / "audit.json", audit)
    write_json(OUT / "input_evidence.json", {"frozen_original": proof, "gate_a_reused_metadata": sources})
    _, peak = memory_state()
    write_json(OUT / "report.json", {
        "status": "PASS", "queries": len(cohort), "arxiv_pairs": len(matrix) - sum(additions.values()),
        "s2_pairs_unverified": sum(additions.values()), "s2_candidate_keys": sum(map(len, keep.values())),
        "s2_pairs_by_range": dict(additions), "alias_counts": counts, "metrics": summary,
        "runtime": {"total_seconds": time.perf_counter() - start, "scoring_seconds": scoring_seconds,
                    "peak_working_set_bytes": peak},
        "sha256": {name: sha(OUT / name) for name in (
            "test_query_metrics.csv", "test_top5.csv", "alias_decisions.csv", "audit.json",
            "input_evidence.json", "protocol_lock.json", "test_opened.json")},
    })
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        result = run()
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"[BLOCKED] {error}\n")
    for name, group in result.items():
        scores = group["all"]
        print(f"[PASS] {name}: {scores['base']['mrr_at_5']:.6f} -> {scores['expanded']['mrr_at_5']:.6f}")


if __name__ == "__main__":
    main()
