#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Resume Hard Validation evaluation from models saved by the previous run.

THIS SCRIPT NEVER TRAINS, NEVER READS OFFICIAL VALID/TEST, NEVER EDITS THE
PREVIOUS OUTPUT DIRECTORY.  It uses exact same evaluation definitions as
M3_R1_HARD_VALID_TRAIN_COMPARE.py but reads validation columns UNIQUELY.

In the user's *existing* .venv, from the project root:
    python .\M3_R1_HARD_VALID_EVAL_RESUME.py `
      --prepared-dir .\outputs\r1_hardval_prepared_01 `
      --trained-dir .\outputs\r1_hardval_train_compare_01 `
      --out-dir .\outputs\r1_hardval_eval_resume_01

Requirements: the original M3_R1_HARD_VALID_TRAIN_COMPARE.py and its two saved
joblib model files. Input Parquets are read only, output is a NEW directory.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--prepared-dir', type=Path, required=True)
    p.add_argument('--trained-dir', type=Path, required=True)
    p.add_argument('--out-dir', type=Path, required=True)
    args = p.parse_args()

    import numpy as np
    import pandas as pd
    import joblib

    original_path = Path(__file__).resolve().parent / 'M3_R1_HARD_VALID_TRAIN_COMPARE.py'
    if not original_path.is_file():
        raise FileNotFoundError(f'Missing original script in same folder: {original_path}')

    spec = importlib.util.spec_from_file_location('m3_r1_hard_valid_source', original_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'Cannot load {original_path}')
    src = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(src)

    prepared = args.prepared_dir.resolve()
    trained = args.trained_dir.resolve()
    out = args.out_dir.resolve()
    # Verifies the PREP protocol, SHA256 of both Parquets, holdout IDs, positive counts,
    # and refuses pre-existing output directories. May scan the full train file for SHA.
    manifest, manifest_path, paths = src.verify_inputs(prepared, out)
    src.check(trained.is_dir(), f'Model directory not found: {trained}')
    src.check(not out.exists(), f'Output directory already exists: {out}')
    src.check(not (out == trained or out.is_relative_to(trained)),
              'Resume output must NOT be inside the previous trained directory')
    src.check(trained != prepared, 'Model directory cannot be the prepared-data directory')
    src.check(len(src.FEATURES) == 13, 'Expected 13 features in source script')
    src.check('doi_match' not in src.FEATURES, 'DOI feature must NOT be in these models')

    lr_path = trained / 'lr13_hardval_model.joblib'
    lgb_path = trained / 'lgbm13_hardval_model.joblib'
    src.check(lr_path.is_file() and lgb_path.is_file(),
              'Previous run did not save BOTH models; cannot resume without retraining')

    # Only load model files that THIS script previously created and the user trusts.
    lr_payload = joblib.load(lr_path)
    lgb_payload = joblib.load(lgb_path)
    for name, obj in [('LR13', lr_payload), ('LGBM13', lgb_payload)]:
        src.check(isinstance(obj, dict), f'{name} model payload format mismatch')
        src.check(obj.get('protocol') == src.PROTOCOL, f'{name} source training protocol mismatch')
        src.check(obj.get('features') == src.FEATURES, f'{name} feature order mismatch')
    lr = lr_payload['pipeline']
    lgb = lgb_payload['model']
    src.check(hasattr(lr, 'predict_proba') and hasattr(lgb, 'predict_proba'),
              'One or both models lack predict_proba')
    scaler = lr.named_steps['standardscaler']
    classifier = lr.named_steps['logisticregression']
    n_lr = int(scaler.n_features_in_)
    n_lr_clf = int(classifier.n_features_in_)
    n_lgb = int(lgb.n_features_in_)
    src.check(n_lr == n_lr_clf == n_lgb == len(src.FEATURES),
              f'Model dimensions disagree: LR scaler={n_lr}, LR classifier={n_lr_clf}, '
              f'LGBM={n_lgb}, expected={len(src.FEATURES)}')
    src.check(set(lr.classes_) == {0, 1} and set(lgb.classes_) == {0, 1},
              'Binary classes 0/1 missing from models')
    print(f'[PASS] Saved LR13 + LGBM13 loaded: {len(src.FEATURES)} features, no retraining', flush=True)

    # KEY FIX: title_exact already appears in FEATURES; never request it twice!
    cols = list(dict.fromkeys(src.META + src.FEATURES + ['partition']))
    src.check(len(cols) == len(set(cols)), 'Internal error: repeated read columns')
    valid = pd.read_parquet(paths['hard_validation'], columns=cols)
    src.check(valid.columns.is_unique, 'Duplicate columns returned from Parquet')
    src.check(len(valid) == src.EXPECTED['hard_validation']['pairs'],
              'Hard Validation row count mismatch')
    src.check(int(valid['label'].sum()) == 34, 'Hard Validation positive count mismatch')
    src.check(valid['partition'].eq('train').all(), 'Unexpected original partition marker')
    X = valid[src.FEATURES].to_numpy(dtype=np.float64)
    src.check(X.shape == (len(valid), 13),
              f'Inference feature matrix must have 13 columns; got {X.shape}')
    src.check(np.isfinite(X).all(), 'Hard Validation has invalid numeric features')
    print('[PASS] Hard Validation: 7,200 pairs / 100 queries, unique 13-feature matrix', flush=True)

    report, query_rows, top_rows = src.evaluate_hard_validation(valid, {'LR13': lr, 'LGBM13': lgb})
    report['status'] = 'PASS'
    report['protocol'] = 'M3_R1_HARD_VALID_EVAL_RESUME_V1_2026-11-29'
    report['diagnostic_only'] = True
    report['evaluation_only_no_refit'] = True
    report['previous_run_trained_models_reused'] = True
    report['original_valid_test_not_opened'] = True
    report['inputs'] = {
        'prepared_manifest_sha256': src.sha256(manifest_path),
        'hard_train_sha256': manifest['partition']['development_train']['sha256'],
        'hard_valid_sha256': manifest['partition']['hard_validation']['sha256'],
        'lr13_model_sha256': src.sha256(lr_path),
        'lgbm13_model_sha256': src.sha256(lgb_path),
        'training_script_sha256': src.sha256(original_path),
    }
    report['training'] = {
        'features': src.FEATURES,
        'LR13': 'Pre-trained StandardScaler + LogisticRegression (saved before evaluation failure)',
        'LGBM13': 'Pre-trained LGBMClassifier, 300 estimators (saved before evaluation failure)',
        'training_resumed': False,
        'models_loaded_from': str(trained),
    }
    report['warnings'].append('Evaluation recovered from previously saved models; training NOT rerun.')

    # Create after validating input & models; never overwrite anything from the failed run.
    out.mkdir(parents=True, exist_ok=False)
    src.csv_write(out / 'hardval_query_metrics.csv', query_rows)
    src.csv_write(out / 'hardval_top5.csv', top_rows)
    src.csv_write(out / 'hardval_feature_importance.csv',
                  src.feature_importance({'LR13': lr, 'LGBM13': lgb}))
    src.json_write(out / 'hardval_metrics.json', report)
    (out / 'hardval_comparison.md').write_text(src.render_markdown(report), encoding='utf-8')
    run_manifest = {
        'status': 'PASS',
        'protocol': report['protocol'],
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'evaluation_scope': 'Hard Validation ONLY; selected from original Train',
        'independent_test': False,
        'official_range1_valid_test_opened': False,
        'models_loaded_no_fit': True,
        'models': {
            'LR13': {'path': str(lr_path), 'sha256': src.sha256(lr_path)},
            'LGBM13': {'path': str(lgb_path), 'sha256': src.sha256(lgb_path)},
        },
        'source_training_script': str(original_path),
        'source_training_script_sha256': src.sha256(original_path),
        'source_preparation_manifest_sha256': src.sha256(manifest_path),
        'report': 'hardval_metrics.json',
        'report_sha256': src.sha256(out / 'hardval_metrics.json'),
        'note': 'Do not treat this selected diagnostic as blind/official Test',
    }
    src.json_write(out / 'hardval_run_manifest.json', run_manifest)

    for name in src.METHODS:
        z = report['overall']['methods'][name]
        print(f"[HARD VALID] {name}: MRR@5={z['mrr_at_5_all']:.6f}; "
              f"positive_top1={z['top1_positive']}/34; Q=100", flush=True)
    for name in ('LR13', 'LGBM13'):
        z = report['overall']['versus_b2_positive_only'][name]
        print(f"[VS B2] {name}: RR better={z['positive_rr_better']} "
              f"worse={z['positive_rr_worse']} fixed_top1={z['fixed_b2_not_top1']} "
              f"broke_top1={z['broke_b2_top1']}", flush=True)
    print(f'[SUCCESS] Evaluation-only resumed, no Test: {out / "hardval_metrics.json"}', flush=True)


if __name__ == '__main__':
    main()
