"""Deterministic query assignment and equivalent missing-metadata features."""

import hashlib
import json

from src.m3_matching.cleaning import prepare_bibtex_record
from src.m3_matching.ml_original.source_qa import read_json, require

SCENARIO = "mixed_single_field_50pct"
SEED = 42
GROUPS = ("title", "authors", "year", "doi")
SPLIT_SHA = "2d78753932b545455c73f0e800714ebd23524eae0367899d9491707d37ce9524"
MISSING = {
    "title": {"title_levenshtein": 0.0, "title_token_sort": 0.0, "title_token_set": 0.0,
              "title_jaccard": 0.0, "title_exact": 0.0, "title_len_diff_ratio": 1.0},
    "authors": {"author_jaccard": 0.0, "author_first_match": 0.0, "author_any_match": 0.0},
    "year": {"year_diff": 99.0, "year_exact": -1.0, "year_missing": 1.0},
    "doi": {"doi_match": 0.0},
}
ALIASES = {
    "title": ("title", "bib_title", "title_norm"),
    "authors": ("authors", "bib_authors", "authors_norm", "author"),
    "year": ("year", "bib_year", "year_norm"),
    "doi": ("doi", "bib_doi", "DOI", "doi_norm"),
}
NORMALIZED_MISSING = {"title_norm": "", "authors_norm": (), "year_norm": None, "doi_norm": ""}


def verify_policy(path):
    policy = read_json(path)
    require(policy == {
        "scenario": SCENARIO, "seed": SEED, "hash": "SHA-256",
        "hash_input": "compact UTF-8 JSON array [scenario, seed, arxiv_id, citation_key] without ASCII escaping",
        "selection": "byte 0 modulo 2 equals 0", "group_selection": "byte 1 modulo 4",
        "groups": list(GROUPS),
        "scope": "normalized BibTeX input of every candidate pair for the selected query",
        "primary": "LR14", "pipeline1_split_sha256": SPLIT_SHA,
    }, "Unexpected masking policy")
    return policy


def assignment(arxiv_id, citation_key):
    key = json.dumps([SCENARIO, SEED, arxiv_id, citation_key],
                     ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(key).digest()
    return GROUPS[digest[1] % len(GROUPS)] if digest[0] % 2 == 0 else None


def mask_bibtex(raw, group):
    """Clear the selected input of the vectorizer after the existing cleanup."""
    cleaned = prepare_bibtex_record(raw)
    if group is not None:
        for name in ALIASES[group]:
            cleaned.pop(name, None)
        normalized = f"{group}_norm"
        cleaned[normalized] = NORMALIZED_MISSING[normalized]
    return cleaned


def mask_vector(vector, group):
    if group is None:
        return dict(vector)
    return {**vector, **MISSING[group]}
