#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""M3 / Range 1 v2: READ-ONLY difficulty analysis of TRAIN pairs.

No model training. No Validation/Test Parquet access. Does not alter any source.

B1 = title_levenshtein
B2 = .7*title_levenshtein + .2*author_jaccard + .1*year_exact
B3 = title_token_set (NEW simple baseline)
Stable tie-breaking preserves candidate order in the source file, matching
M3_RANGE1_V2_MODEL.py. All 3 measures rank only within a BibTeX query.

Example (PowerShell, from project root with activated existing .venv):
 python .\M3_R1_TRAIN_DIFFICULTY_AUDIT.py `
   --train-parquet .\data\range_1\prepared_dataset\train_pairs.parquet `
   --preflight-manifest .\outputs\r1v2_preflight\range1_v2_preflight.json `
   --out-dir .\outputs\r1_train_difficulty_01

The source file MUST be the Train split, NOT dataset_pairs, Valid or Test.
The five manual IDs below were identified from actual Range 1 manual label JSONs.
If your manual source pool changes, supply --manual-pubs explicitly.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import heapq
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

SCRIPT_PROTOCOL = 'M3_R1_TRAIN_DIFFICULTY_READ_ONLY_V1'
EXPECTED_MANUAL_PUBS = (
    '2609.39989', '2610.00928', '2610.01282',
    '2610.01936', '2610.02014',
)
COLS = (
    'arxiv_id', 'partition', 'citation_key', 'ref_arxiv_id',
    'groundtruth_arxiv_id', 'label',
    'title_levenshtein', 'title_token_set', 'title_exact',
    'title_len_diff_ratio', 'author_jaccard', 'year_exact',
)
METHODS = ('B1', 'B2', 'B3')
Q_FIELDS = (
    'arxiv_id', 'citation_key', 'label_source_by_pub', 'gt_category',
    'groundtruth_arxiv_id', 'candidate_count', 'positive_title_bucket',
    'positive_title_levenshtein', 'positive_title_token_set',
    'positive_title_exact', 'positive_title_len_diff_ratio',
    'possible_title_contamination_proxy', 'top_b1_ref_arxiv_id',
    'top_b1_score', 'top_b1_title_exact', 'top_b1_title_token_set',
    'top_b1_margin', 'top_b2_margin', 'top_b3_margin',
    'possible_gt_null_false_negative_proxy',
    'B1_rank', 'B2_rank', 'B3_rank',
    'B1_rr_at_5', 'B2_rr_at_5', 'B3_rr_at_5',
    'B3_beats_B1', 'B2_beats_B1',
)
P_FIELDS = (
    'arxiv_id', 'label_source_by_pub', 'queries', 'positive', 'gt_null',
    'gt_outside_pool', 'candidate_pairs', 'positive_exact_title',
    'positive_near_exact_title', 'positive_fuzzy_title',
    'positive_low_similarity_title', 'possible_contaminated_positive',
    'gt_null_high_similarity_candidates',
    'B1_top1_positive', 'B2_top1_positive', 'B3_top1_positive',
    'B1_mrr_at_5_all', 'B2_mrr_at_5_all', 'B3_mrr_at_5_all',
    'B1_mrr_at_5_positive_only', 'B2_mrr_at_5_positive_only',
    'B3_mrr_at_5_positive_only', 'B1_missed_top1', 'B1_missed_top5',
    'B3_beats_B1_queries', 'B2_beats_B1_queries', 'diagnostic_difficulty_score',
)


def require(cond: bool, message: str) -> None:
    if not cond:
        raise ValueError(message)


def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def as_float(x, field: str) -> float:
    v = float(x)
    require(math.isfinite(v), f'Non-finite {field}: {x!r}')
    return v


def safe_div(n: float, d: int):
    return float(n / d) if d else None


def title_bucket(lev: float, is_exact: float) -> str:
    # Mutually exclusive groups for KNOWN positive pairs only.
    if is_exact >= 0.5:
        return 'exact'
    if lev >= 0.95:
        return 'near_exact_lev_ge_0_95'
    if lev >= 0.80:
        return 'fuzzy_lev_0_80_to_0_95'
    return 'low_similarity_lev_lt_0_80'


def classify_pub(pub_id: str, manual_pubs: set[str]) -> str:
    return 'manual' if pub_id in manual_pubs else 'automatic_assumed'


def evaluate_query(rows: list[dict], manual_pubs: set[str]) -> dict:
    """Pure function: evaluate one contiguous query with original stable ordering."""
    require(bool(rows), 'Empty BibTeX query')
    p = str(rows[0]['arxiv_id'])
    k = str(rows[0]['citation_key'])
    refs = []
    gt_values = set()
    vals = {name: [] for name in ('title_levenshtein', 'title_token_set',
                                  'title_exact', 'title_len_diff_ratio',
                                  'author_jaccard', 'year_exact')}
    labels = []
    for row in rows:
        require(str(row['arxiv_id']) == p and str(row['citation_key']) == k,
                f'Non-contiguous query detected: {p}/{k}')
        require(str(row['partition']) == 'train', f'Non-Train data read at {p}/{k}')
        rid = str(row['ref_arxiv_id'] or '')
        require(rid != '', f'Blank candidate ID: {p}/{k}')
        refs.append(rid)
        gt = row['groundtruth_arxiv_id']
        gt_values.add(None if gt is None or gt == '' else str(gt))
        y = int(row['label'])
        require(y in (0, 1), f'Non-binary label: {p}/{k}')
        labels.append(y)
        for field in vals:
            vals[field].append(as_float(row[field], field))
    require(len(refs) == len(set(refs)), f'Duplicate candidate: {p}/{k}')
    require(len(gt_values) == 1, f'Inconsistent groundtruth: {p}/{k}')
    gt = next(iter(gt_values))
    yy = np.asarray(labels, dtype=np.int8)
    require(int(yy.sum()) <= 1, f'Multiple positive labels: {p}/{k}')
    require(all(int(y) == int(gt is not None and r == gt)
                for y, r in zip(labels, refs)), f'Label/GT mismatch: {p}/{k}')
    x = {field: np.asarray(values, dtype=np.float64) for field, values in vals.items()}
    scores = {
        'B1': x['title_levenshtein'],
        'B2': .7 * x['title_levenshtein'] + .2 * x['author_jaccard'] + .1 * x['year_exact'],
        'B3': x['title_token_set'],
    }
    positive = int(yy.sum())
    pos_idx = int(np.flatnonzero(yy == 1)[0]) if positive else None
    kind = ('positive_in_pool' if positive else
            'known_gt_outside_pool' if gt is not None else 'gt_null_label')
    out = {
        'arxiv_id': p, 'citation_key': k,
        'label_source_by_pub': classify_pub(p, manual_pubs),
        'gt_category': kind, 'groundtruth_arxiv_id': gt,
        'candidate_count': len(rows), 'positive_title_bucket': '',
        'positive_title_levenshtein': None,
        'positive_title_token_set': None,
        'positive_title_exact': None,
        'positive_title_len_diff_ratio': None,
        'possible_title_contamination_proxy': 0,
        'possible_gt_null_false_negative_proxy': 0,
    }
    if positive:
        lev = float(x['title_levenshtein'][pos_idx])
        ts = float(x['title_token_set'][pos_idx])
        ex = float(x['title_exact'][pos_idx])
        length_diff = float(x['title_len_diff_ratio'][pos_idx])
        out.update(positive_title_bucket=title_bucket(lev, ex),
                   positive_title_levenshtein=lev,
                   positive_title_token_set=ts,
                   positive_title_exact=ex,
                   positive_title_len_diff_ratio=length_diff,
                   # This is NOT proof of a URL/citation in raw BibTeX.
                   possible_title_contamination_proxy=int(
                       ts >= .95 and lev < .80 and length_diff >= .30))
    for name in METHODS:
        order = np.argsort(-scores[name], kind='stable')
        ppos = np.flatnonzero(yy[order] == 1)
        rank = int(ppos[0]) + 1 if len(ppos) else None
        out[name+'_rank'] = rank
        out[name+'_rr_at_5'] = float(1.0 / rank) if rank and rank <= 5 else 0.0
        out[f'top_{name.lower()}_margin'] = (
            float(scores[name][order[0]] - scores[name][order[1]])
            if len(order) > 1 else None)
        if name == 'B1':
            i = int(order[0])
            out['top_b1_ref_arxiv_id'] = refs[i]
            out['top_b1_score'] = float(scores[name][i])
            out['top_b1_title_exact'] = int(x['title_exact'][i] >= .5)
            out['top_b1_title_token_set'] = float(x['title_token_set'][i])
    if kind == 'gt_null_label':
        # High score may be a real match, a near duplicate, or a genuine no-match.
        # Treat as REVIEW CANDIDATE ONLY, never relabel from this script.
        out['possible_gt_null_false_negative_proxy'] = int(
            out['top_b1_score'] >= .95 or
            (out['top_b1_title_token_set'] >= .99 and out['top_b1_score'] >= .65))
    out['B3_beats_B1'] = int(out['B3_rr_at_5'] > out['B1_rr_at_5'])
    out['B2_beats_B1'] = int(out['B2_rr_at_5'] > out['B1_rr_at_5'])
    return out


def new_stats():
    return dict(queries=0, positive=0, gt_null=0, gt_outside_pool=0,
                candidate_pairs=0, positive_exact_title=0,
                positive_near_exact_title=0, positive_fuzzy_title=0,
                positive_low_similarity_title=0,
                possible_contaminated_positive=0,
                gt_null_high_similarity_candidates=0,
                B1_top1_positive=0, B2_top1_positive=0, B3_top1_positive=0,
                B1_missed_top1=0, B1_missed_top5=0,
                B3_beats_B1_queries=0, B2_beats_B1_queries=0,
                B1_rr_sum=0.0, B2_rr_sum=0.0, B3_rr_sum=0.0)


def tally(stats: dict, item: dict):
    stats['queries'] += 1
    stats['candidate_pairs'] += item['candidate_count']
    kind = item['gt_category']
    stats['positive'] += kind == 'positive_in_pool'
    stats['gt_null'] += kind == 'gt_null_label'
    stats['gt_outside_pool'] += kind == 'known_gt_outside_pool'
    if kind == 'positive_in_pool':
        b = item['positive_title_bucket']
        field = {
            'exact': 'positive_exact_title',
            'near_exact_lev_ge_0_95': 'positive_near_exact_title',
            'fuzzy_lev_0_80_to_0_95': 'positive_fuzzy_title',
            'low_similarity_lev_lt_0_80': 'positive_low_similarity_title',
        }[b]
        stats[field] += 1
        stats['possible_contaminated_positive'] += item['possible_title_contamination_proxy']
        for method in METHODS:
            stats[method+'_top1_positive'] += item[method+'_rank'] == 1
        stats['B1_missed_top1'] += item['B1_rank'] != 1
        stats['B1_missed_top5'] += item['B1_rank'] is None or item['B1_rank'] > 5
        stats['B3_beats_B1_queries'] += item['B3_beats_B1']
        stats['B2_beats_B1_queries'] += item['B2_beats_B1']
    if kind == 'gt_null_label':
        stats['gt_null_high_similarity_candidates'] += item['possible_gt_null_false_negative_proxy']
    for method in METHODS:
        stats[method+'_rr_sum'] += item[method+'_rr_at_5']


def to_publication_row(pub: str, st: dict, manual_pubs: set[str]):
    out = {k: v for k, v in st.items() if not k.endswith('_rr_sum')}
    out['arxiv_id'] = pub
    out['label_source_by_pub'] = classify_pub(pub, manual_pubs)
    for method in METHODS:
        out[method+'_mrr_at_5_all'] = safe_div(st[method+'_rr_sum'], st['queries'])
        out[method+'_mrr_at_5_positive_only'] = safe_div(st[method+'_rr_sum'], st['positive'])
    # Label-based difficulty for DIAGNOSTIC selection only, never an unbiased Test.
    # A percentage is used to avoid ranking only by publication size.
    pos = st['positive']
    if pos:
        difficulty = (3.0 * st['B1_missed_top5'] +
                      1.5 * (st['B1_missed_top1'] - st['B1_missed_top5']) +
                      1.0 * st['possible_contaminated_positive'] +
                      0.25 * st['positive_low_similarity_title']) / pos
    else:
        difficulty = None
    out['diagnostic_difficulty_score'] = difficulty
    return {k: out.get(k) for k in P_FIELDS}


def write_csv_header(path: Path, fields):
    f = path.open('x', newline='', encoding='utf-8-sig')
    w = csv.DictWriter(f, fieldnames=list(fields), extrasaction='ignore')
    w.writeheader()
    return f, w


def json_write(path: Path, doc):
    with path.open('x', encoding='utf-8') as f:
        json.dump(doc, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write('\n')


def recommend_hard_holdout(pub_rows: list[dict], manual_pubs: set[str], focus: str):
    byid = {r['arxiv_id']: r for r in pub_rows}
    manual = byid.get(focus)
    if manual is not None:
        require(manual['label_source_by_pub'] == 'manual',
                f'Focus publication {focus} not in known manual publication list')
    # Eligibility deliberately requires >=20 resolved queries and >=5 known positives.
    # Prevents very small, cherry-picked auto publications from winning.
    auto = [r for r in pub_rows
            if r['arxiv_id'] not in manual_pubs and
            r['queries'] >= 20 and r['positive'] >= 5]
    auto.sort(key=lambda r: (
        -float(r['diagnostic_difficulty_score'] or 0.0),
        -int(r['B1_missed_top1']),
        r['arxiv_id']))
    suggested_auto = auto[0] if auto else None
    return {
        'purpose': 'Development diagnostic VALIDATION only; NOT a blind/final Test.',
        'manual_candidate': manual,
        'auto_candidate': suggested_auto,
        'top_10_automatic_candidates': auto[:10],
        'candidate_selection_note': (
            'Selected using TRAIN labels and B1 failures, so biased toward difficult cases. '
            'Repartition / refit from scratch; exclude BOTH suggested publications from Train. '
            'Maintain existing original Validation and Test snapshots untouched. '
            'Do not report development diagnostic results as independent Test performance.'),
        'manual_source_note': (
            'Manual IDs from audited Range 1 JSON label source; source origin is NOT '
            'present in train_pairs.parquet. Verify or override with --manual-pubs '
            'if inputs changed.'),
        'ready_for_diagnostic': bool(manual and suggested_auto),
        'needs_new_training': True,
        'trained_model_reused': False,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--train-parquet', required=True, type=Path)
    p.add_argument('--preflight-manifest', type=Path,
                   help='Optional existing range1_v2_preflight.json: verify Train SHA256 only')
    p.add_argument('--out-dir', required=True, type=Path,
                   help='Must be a NEW directory outside the source data directory')
    p.add_argument('--manual-pubs', nargs='+', default=list(EXPECTED_MANUAL_PUBS),
                   help='Actual manually labeled publication IDs; default audited 5 for Range 1')
    p.add_argument('--focus-manual', default='2609.39989',
                   help='Manual publication to consider for Hard Validation')
    p.add_argument('--batch-size', type=int, default=75000)
    p.add_argument('--max-hard-examples', type=int, default=300)
    a = p.parse_args(argv)
    require(a.batch_size >= 100, 'batch-size must be at least 100')
    require(a.max_hard_examples >= 1, 'max-hard-examples must be >=1')
    src = a.train_parquet.expanduser().resolve()
    outdir = a.out_dir.expanduser().resolve()
    require(src.is_file(), f'Train file does not exist: {src}')
    require(src.name == 'train_pairs.parquet',
            f'Only train_pairs.parquet is allowed, received: {src.name}')
    require(not outdir.exists(), f'Output directory already exists: {outdir}')
    require(not outdir.is_relative_to(src.parent),
            'Output directory must be OUTSIDE the source data directory')
    manual_pubs = {str(x).strip() for x in a.manual_pubs}
    require(a.focus_manual in manual_pubs,
            '--focus-manual must be included in --manual-pubs')
    require(len(manual_pubs) >= 1 and '' not in manual_pubs,
            'No valid --manual-pubs provided')

    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise SystemExit('Missing pyarrow. Activate project .venv and install pyarrow.') from exc
    pf = pq.ParquetFile(src)
    missing = set(COLS) - set(pf.schema_arrow.names)
    require(not missing, f'Missing required features/columns: {sorted(missing)}')
    source_sha256 = hash_file(src)
    if a.preflight_manifest:
        pre = a.preflight_manifest.expanduser().resolve()
        require(pre.is_file(), f'Preflight manifest missing: {pre}')
        m = json.loads(pre.read_text(encoding='utf-8-sig'))
        require(m.get('status') == 'PASS', 'Preflight status is not PASS')
        train = (m.get('split') or {}).get('train') or {}
        require(train.get('sha256') == source_sha256,
                'Train parquet differs from frozen Preflight manifest')
        require(pf.metadata.num_rows == train.get('pairs'),
                'Train pair count differs from Preflight manifest')
    total_pairs = pf.metadata.num_rows
    require(total_pairs > 0, 'Empty Train parquet')
    outdir.mkdir(parents=True, exist_ok=False)
    stats = collections.defaultdict(new_stats)
    overall = new_stats()
    by_source = collections.defaultdict(new_stats)
    buckets = collections.Counter()
    null_alert_count = 0
    hard_count = 0
    seen_queries = set()
    current_key = None
    current_rows = []
    rowcount = 0
    queries = 0
    sampled_hard = 0
    hard_heap = []  # Keep the most severe hard examples, not just first encountered.
    qfile, qw = write_csv_header(outdir/'r1_difficulty_report.csv', Q_FIELDS)
    nfile, nw = write_csv_header(outdir/'r1_gt_null_review_candidates.csv', Q_FIELDS)

    def flush():
        nonlocal queries, current_rows, current_key, sampled_hard, null_alert_count, hard_count
        if current_key is None:
            return
        item = evaluate_query(current_rows, manual_pubs)
        qw.writerow(item)
        tally(overall, item)
        tally(stats[item['arxiv_id']], item)
        tally(by_source[item['label_source_by_pub']], item)
        buckets[item['positive_title_bucket'] or item['gt_category']] += 1
        queries += 1
        is_hard = (item['gt_category'] == 'positive_in_pool' and
                   (item['B1_rank'] != 1 or
                    item['possible_title_contamination_proxy'] or
                    item['positive_title_bucket'] == 'low_similarity_lev_lt_0_80'))
        if is_hard:
            hard_count += 1
            # Larger B1 rank = more difficult; very low similarity and a
            # substring-like title additionally increase review priority.
            r = int(item['B1_rank'] or 10**6)
            severity = (100 if r > 5 else 0) + min(r, 10**6) + \
                10 * int(item['possible_title_contamination_proxy']) + \
                2 * int(item['positive_title_bucket'] == 'low_similarity_lev_lt_0_80')
            entry = (severity, -hard_count, item)
            if len(hard_heap) < a.max_hard_examples:
                heapq.heappush(hard_heap, entry)
            elif entry[:2] > hard_heap[0][:2]:
                heapq.heapreplace(hard_heap, entry)
        if item['possible_gt_null_false_negative_proxy']:
            nw.writerow(item)
            null_alert_count += 1
        current_key = None
        current_rows = []

    try:
        for batch in pf.iter_batches(batch_size=a.batch_size, columns=list(COLS)):
            data = batch.to_pydict()
            n = len(data['arxiv_id'])
            for i in range(n):
                row = {c: data[c][i] for c in COLS}
                q = (str(row['arxiv_id']), str(row['citation_key']))
                require(bool(q[0]) and bool(q[1]), 'Blank publication/key')
                if q != current_key:
                    flush()
                    require(q not in seen_queries,
                            f'Query non-contiguous in Parquet, cannot preserve original ranking: {q}')
                    seen_queries.add(q)
                    current_key = q
                current_rows.append(row)
            rowcount += n
            if rowcount and rowcount % 1_000_000 < n:
                print(f'[SCAN] {rowcount:,}/{total_pairs:,} Train pairs', flush=True)
        flush()
    finally:
        qfile.close()
        nfile.close()
    require(rowcount == total_pairs, 'Train row count mismatch')
    sampled_hard = len(hard_heap)
    with (outdir/'r1_top_hard_examples.csv').open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(Q_FIELDS))
        writer.writeheader()
        writer.writerows(item for _, _, item in sorted(hard_heap, reverse=True))
    require(queries == len(seen_queries), 'Query count mismatch')
    pub_rows = [to_publication_row(pid, st, manual_pubs) for pid, st in stats.items()]
    pub_rows.sort(key=lambda r: r['arxiv_id'])
    with (outdir/'r1_publication_summary.csv').open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(P_FIELDS))
        writer.writeheader()
        writer.writerows(pub_rows)
    chosen = recommend_hard_holdout(pub_rows, manual_pubs, a.focus_manual)
    json_write(outdir/'r1_hard_validation_plan.json', chosen)
    summary = {
        'status': 'PASS', 'protocol': SCRIPT_PROTOCOL,
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'train_parquet': str(src), 'train_sha256': source_sha256,
        'train_pairs': rowcount, 'train_queries': queries,
        'train_publications': len(pub_rows),
        'manual_pub_ids_assumed_from_verified_range1_labels': sorted(manual_pubs),
        'methods': {'B1': 'title_levenshtein',
                    'B2': '0.7*title_levenshtein + 0.2*author_jaccard + 0.1*year_exact',
                    'B3': 'title_token_set'},
        'total': to_publication_row('ALL_TRAIN', overall, set()),
        'by_label_origin_assumed': {
            name: {**to_publication_row(name, st, set()), 'label_source_by_pub': name}
            for name, st in by_source.items()
        },
        'distribution': dict(buckets),
        'hard_queries_total': hard_count,
        'hard_examples_saved': sampled_hard,
        'gt_null_high_similarity_candidates': null_alert_count,
        'limitations': [
            'ONLY original Train pairs examined; no Validation/Test files or model files opened.',
            'GT-null in pair data cannot identify manual no_match vs automatic auto_no_match.',
            'Title contamination is a NUMERIC-FEATURE PROXY, not proof of URL/citation; inspect original BibTeX to confirm.',
            'Auto-label heuristic uses Title/Author/Year, overlapping B1/B2 features: possible evaluation circularity.',
            'B1/B2/B3 use stable original candidate order to resolve ties; tie-sensitive.',
            'Hard-Validation publications selected using known TRAIN difficulty are diagnostic, not an independent test.',
            'Changing publication split requires a FRESH model fit; never reuse original LR13/LGBM13 as trained models.',
            'Rows are labeled queries only; manual unknown entries excluded by upstream pair construction.',
        ],
    }
    json_write(outdir/'r1_difficulty_summary.json', summary)
    lines = [
        '# M3 Range 1 / TRAIN-only difficulty audit', '',
        f'- Input: `{src}`',
        f'- SHA256: `{source_sha256}`',
        f'- Train pairs: **{rowcount:,}**',
        f'- Train labeled queries: **{queries:,}**',
        f'- Train publications: **{len(pub_rows):,}**',
        f'- Positive queries: **{overall["positive"]:,}**',
        f'- GT-null queries: **{overall["gt_null"]:,}**',
        f'- Known GT outside pool: **{overall["gt_outside_pool"]:,}**', '',
        '| Method | MRR@5 on labeled Train queries | MRR@5 positive-only (diagnostic) | Positive Top-1 |',
        '|---|---:|---:|---:|',
    ]
    for method in METHODS:
        lines.append(f'| {method} | {safe_div(overall[method+"_rr_sum"],queries):.6f} | '
                     f'{safe_div(overall[method+"_rr_sum"],overall["positive"]):.6f} | '
                     f'{overall[method+"_top1_positive"]:,}/{overall["positive"]:,} |')
    lines += ['', '## Title buckets among positive candidate pairs', '']
    for category, field in [('Exact','positive_exact_title'),
                            ('Near-exact (0.95 <= lev < 1)','positive_near_exact_title'),
                            ('Fuzzy (0.80 <= lev < 0.95)','positive_fuzzy_title'),
                            ('Low similarity (lev < 0.80)','positive_low_similarity_title')]:
        lines.append(f'- {category}: **{overall[field]:,}**')
    lines += [
        f'- Possible contaminated titles (proxy only): **{overall["possible_contaminated_positive"]:,}**',
        f'- B1 not Top-1 on positive queries: **{overall["B1_missed_top1"]:,}**',
        f'- B1 not Top-5 on positive queries: **{overall["B1_missed_top5"]:,}**',
        f'- B3 yields larger RR@5 than B1: **{overall["B3_beats_B1_queries"]:,}**',
        f'- GT-null with highly similar top candidate: **{null_alert_count:,}** (review only)',
        '', '## Suggested hard diagnostic Validation (both from Train)', '',
        f'- Manual: `{chosen["manual_candidate"]["arxiv_id"]}`' if chosen['manual_candidate'] else '- Manual: not found in Train',
        f'- Automatic: `{chosen["auto_candidate"]["arxiv_id"]}`' if chosen['auto_candidate'] else '- Automatic: no eligible candidate',
        '- **Do not use the old trained model** after moving either publication out of Train.',
        '- Selected using Train outcomes: this is not an unbiased final Test.', '',
        '## Limitations', '',
        '- Only a numeric **suspected noisy title proxy** can be computed from pair features.',
        '- Cannot distinguish real no-match from uncertain auto-no-match without source label JSON.',
        '- This does not establish real-world accuracy on unlabeled examples.',
    ]
    (outdir/'r1_difficulty_README.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    print(f'[PASS] TRAIN ONLY: {rowcount:,} pairs / {queries:,} queries / {len(pub_rows):,} pubs', flush=True)
    for m in METHODS:
        print(f'[BASELINE] {m} Train MRR@5={safe_div(overall[m+"_rr_sum"], queries):.6f}; '
              f'positive Top-1={overall[m+"_top1_positive"]:,}/{overall["positive"]:,}', flush=True)
    print(f'[DIFFICULT] B1 misses Top-1 on {overall["B1_missed_top1"]:,} known positives; '
          f'B3 improves RR@5 on {overall["B3_beats_B1_queries"]:,}', flush=True)
    print(f'[HARD VALIDATION] manual={a.focus_manual if chosen["manual_candidate"] else "N/A"}; '
          f'auto={chosen["auto_candidate"]["arxiv_id"] if chosen["auto_candidate"] else "N/A"}', flush=True)
    print(f'[SUCCESS] Reports saved to {outdir}', flush=True)


if __name__ == '__main__':
    main()
