"""Run the read-only Expanded Validation pilot."""

import argparse
from pathlib import Path

from .pilot import POLICY, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, default=POLICY)
    args = parser.parse_args()
    try:
        result = run(args.out, args.protocol)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"[BLOCKED] {error}\n")
    for method, values in result.items():
        print(f"[PASS] {method}: {values['all']['base']['mrr_at_5']:.6f} "
              f"-> {values['all']['expanded']['mrr_at_5']:.6f}")


if __name__ == "__main__":
    main()
