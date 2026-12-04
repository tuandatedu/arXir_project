"""Legacy evaluation stubs. Use the ML evaluators for official MRR@5."""

from __future__ import annotations

from typing import Any, Optional


def reciprocal_rank(groundtruth: Optional[str], candidates: list[Optional[str]], k: int = 5) -> float:
    """Placeholder. Official RR requires validated matching status in the full pool."""
    raise NotImplementedError("TODO(M3): reciprocal_rank")


def mrr_at_k(
    rows: list[dict[str, Any]],
    k: int = 5,
) -> float:
    """Placeholder. Top-k rows alone do not establish which queries are eligible."""
    raise NotImplementedError("TODO(M3): mrr_at_k")


def evaluate_split(partition: str, prediction_rows: list[dict[str, Any]]) -> dict[str, float]:
    """Tính MRR@5 (+ có thể hit@1, hit@5) cho một partition; ghi metrics_m3.json."""
    raise NotImplementedError("TODO(M3): evaluate_split")
