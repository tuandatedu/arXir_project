"""Official M3 MRR@5 and diagnostic counts shared by Validation and Test."""

from math import fsum

QUERY_COLUMNS = ("arxiv_id", "citation_key", "groundtruth_arxiv_id",
                 "positive", "known_gt_outside_pool")
TOP5_COLUMNS = ("method", "arxiv_id", "citation_key", "rank", "ref_arxiv_id", "label", "score")


def query_columns(methods):
    return (*QUERY_COLUMNS, *(f"{method}_{name}" for method in methods
                              for name in ("rr_at_5", "rank")), "top1_disagree")


def query_labels(group, query):
    """Return the single consistent GT and validated binary candidate labels."""
    groundtruth = group["groundtruth_arxiv_id"]
    gt_values = groundtruth.dropna().unique()
    if len(gt_values) > 1 or (len(gt_values) and groundtruth.isna().any()):
        raise ValueError(f"GT mismatch in {query}")

    refs = group["ref_arxiv_id"]
    if refs.isna().any() or refs.duplicated().any():
        raise ValueError(f"Missing or duplicate ref in {query}")

    labels = group["label"]
    if not labels.isin([0, 1]).all() or labels.sum() > 1:
        raise ValueError(f"Invalid label in {query}")
    gt = gt_values[0] if len(gt_values) else None
    expected = refs.astype(str).eq(str(gt)) if gt is not None else 0
    if not labels.eq(expected).all():
        raise ValueError(f"Wrong pair labels in {query}")
    return gt, labels.to_numpy(dtype=int)


def rr_at_5(rank):
    if rank is None:
        return None
    return 1 / rank if rank <= 5 else 0.0


def mean_defined(values):
    defined = [value for value in values if value is not None]
    return fsum(defined) / len(defined) if defined else None


def summarize_queries(rows, methods):
    matches = [row for row in rows if row["positive"] == 1]
    return {
        "queries": len(rows),
        "matching_queries": len(matches),
        "gt_null_queries": sum(row["groundtruth_arxiv_id"] is None for row in rows),
        "known_gt_outside_pool": sum(row["known_gt_outside_pool"] for row in rows),
        "mrr_at_5": {method: mean_defined(row[f"{method}_rr_at_5"] for row in matches)
                     for method in methods},
    }


def summarize_methods(rows, methods):
    summary = summarize_queries(rows, methods)
    mrr = summary.pop("mrr_at_5")
    matches = [row for row in rows if row["positive"] == 1]
    return {
        method: {
            **summary, "mrr_at_5": mrr[method],
            "hit_at_1_positive_only": mean_defined(float(row[f"{method}_rank"] == 1)
                                                   for row in matches),
        } for method in methods
    }


def publication_macro(publications, methods):
    return {method: mean_defined(pub["mrr_at_5"][method] for pub in publications)
            for method in methods}


def summarize_holdouts(rows, methods, holdout_ids, split, k):
    if len(holdout_ids) != len(set(holdout_ids)) or len(holdout_ids) != 2 * k:
        raise ValueError("Invalid Test holdout membership")
    by_pub = {pid: [] for pid in holdout_ids}
    for row in rows:
        pid = row["arxiv_id"]
        if pid not in by_pub:
            raise ValueError(f"Unexpected Test publication: {pid}")
        by_pub[pid].append(row)

    groups = {}
    for source in ("manual", "auto"):
        ids = [pid for pid in holdout_ids if split[pid]["label_source"] == source]
        if len(ids) != k:
            raise ValueError(f"Test must contain {k} {source} publications")
        publications = []
        for pid in ids:
            queries = by_pub[pid]
            if len(queries) != int(split[pid]["labeled_queries"]):
                raise ValueError(f"Test {pid} query count differs from frozen labels")
            publications.append({"publication": pid, **summarize_queries(queries, methods)})
        source_rows = [row for pid in ids for row in by_pub[pid]]
        groups[source] = {
            **summarize_queries(source_rows, methods),
            "publication_count": len(ids),
            "publications": publications,
            "publication_macro_mrr_at_5": publication_macro(publications, methods),
        }
    publications = [pub for group in groups.values() for pub in group["publications"]]
    return groups, publication_macro(publications, methods)


def format_mrr(value):
    return "N/A" if value is None else f"{value:.6f}"
