"""Run the independent M3 Original arXiv-only LR14 experiment."""

import argparse
from pathlib import Path

from .model import test, train
from .outputs import audit, export
from .prepare import prepare
from .source_qa import audit_sources, require, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True,
                        choices=("check", "prepare", "train", "test", "export", "audit", "all"))
    parser.add_argument("--input-dir", type=Path, help="Five verified Range folders and the Drive inventories")
    parser.add_argument("--source-audit", type=Path, help="New QA output (check), or prior PASS report (prepare/all)")
    parser.add_argument("--run-dir", type=Path, help="New directory for this Original run")
    parser.add_argument("--history-ledger", type=Path, action="append", default=[], help="Prior split CSV, repeatable")
    parser.add_argument("--num-threads", type=int, default=4, help="Frozen training CPU threads")
    args = parser.parse_args()
    if args.phase in ("check", "prepare", "audit", "all") and args.input_dir is None:
        parser.error("--input-dir is required for this phase")
    if args.phase in ("check", "prepare", "all") and args.source_audit is None:
        parser.error("--source-audit is required for this phase")
    if args.phase != "check" and args.run_dir is None:
        parser.error("--run-dir is required for this phase")
    if args.num_threads < 1:
        parser.error("--num-threads must be positive")

    try:
        if args.phase == "check":
            require(not args.source_audit.exists(), "Refusing to overwrite source QA report")
            result = audit_sources(args.input_dir)
            write_json(args.source_audit, result)
            require(result["status"] == "PASS", "Source QA failed; see report")
            return
        if args.phase in ("prepare", "all"):
            prepare(args.input_dir, args.source_audit, args.run_dir, args.history_ledger, args.num_threads)
        if args.phase in ("train", "all"):
            train(args.run_dir)
        if args.phase in ("test", "all"):
            test(args.run_dir)
        if args.phase in ("export", "all"):
            export(args.run_dir)
        if args.phase in ("audit", "all"):
            audit(args.run_dir, args.input_dir)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"[FAIL] {exc}\n")


if __name__ == "__main__":
    main()
