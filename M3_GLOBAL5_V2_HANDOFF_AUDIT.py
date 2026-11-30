"""Compatibility CLI for the canonical read-only Global5 V2 handoff audit.

Prefer python -m scripts.m3_global5_v2.M3_GLOBAL5_HANDOFF_AUDIT_V2.
Neither entrypoint trains or recomputes Test scores.
"""
from scripts.m3_global5_v2.M3_GLOBAL5_HANDOFF_AUDIT_V2 import main

if __name__ == '__main__':
    main()
