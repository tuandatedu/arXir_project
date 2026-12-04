"""Pipeline 2 metadata masking with a frozen Original comparison."""

import argparse
from pathlib import Path

from src.m3_matching.ml_original.source_qa import read_json, require, sha, write_json

from .masking import SPLIT_SHA
from .model import test, train
from .outputs import audit, export
from .preflight import check
from .prepare import prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", required=True, choices=("check", "prepare", "train", "test", "export", "audit", "all"))
    for name in ("input-dir", "metadata-dir", "baseline-run", "policy", "report", "run-dir"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--fixture", action="store_true",
                        help="Permit a separate synthetic Original split with at most 100,000 rows")
    args = parser.parse_args()
    try:
        phase = args.phase
        if phase in ("check", "prepare", "all", "audit"):
            require(all((args.input_dir, args.metadata_dir, args.baseline_run)),
                    "Input, metadata and baseline directories are required")
        if phase in ("check", "prepare", "all"):
            require(args.policy and args.report, "Mask policy and preflight report paths are required")
        if phase != "check":
            require(args.run_dir, "Run directory is required")
        expected_split = SPLIT_SHA
        if args.fixture and phase in ("check", "prepare", "all"):
            baseline = read_json(args.baseline_run / "prepared_manifest.json")
            require(sum(part["pairs"] for part in baseline["partitions"].values()) <= 100_000,
                    "Fixture baseline exceeds the permitted synthetic size")
            expected_split = sha(args.baseline_run / "publication_split.csv")
            require(expected_split != SPLIT_SHA, "The real snapshot cannot use fixture mode")
        if phase == "check":
            require(not args.report.exists(), "Refusing to overwrite masking preflight report")
            result = check(args.input_dir, args.metadata_dir, args.baseline_run, args.policy, expected_split)
            write_json(args.report, result)
            require(result["status"] == "PASS", f"Masking preflight failed: {args.report}")
        if phase in ("prepare", "all"):
            prepare(args.run_dir, args.baseline_run, args.input_dir, args.metadata_dir, args.policy,
                    args.report, expected_split)
        if phase in ("train", "all"):
            train(args.run_dir)
        if phase in ("test", "all"):
            test(args.run_dir)
        if phase in ("export", "all"):
            export(args.run_dir)
        if phase in ("audit", "all"):
            audit(args.run_dir, args.baseline_run, args.input_dir, args.metadata_dir)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"[FAIL] {error}\n")


if __name__ == "__main__":
    main()
