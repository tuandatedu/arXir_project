"""M3 ML contracts on tiny synthetic data; no model fit or real Test scoring."""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import subprocess
import sys
from types import SimpleNamespace
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.m3_matching.ml import prepare
from src.m3_matching.ml import train_validate as trainer
from src.m3_matching.ml import evaluate_export as exporter
from src.m3_matching.ml import audit as auditor

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = 'M3_GLOBAL5_PUBLICATION_SPLIT_PRETRAIN_v2_2026-11-29'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture
def tiny_snapshot(tmp_path, monkeypatch):
    # Real holdout identities are constants only; all rows below are invented.
    members = {
        'R1': [('2609.00001', 'auto', 'train')],
        'R2': [('2604.10000', 'auto', 'train')],
        'R3': [('2604.01323', 'manual', 'test'), ('2604.03553', 'auto', 'valid')],
        'R4': [('2604.00125', 'manual', 'valid')],
        'R5': [('2603.18656', 'auto', 'test')],
    }
    paths, split_rows = {}, []
    for ran, pubs in members.items():
        rows = []
        for pid, source, partition in pubs:
            split_rows.append(dict(arxiv_id=pid, range=ran, partition=partition,
                                   label_source=source, old_partition='train', labeled_queries=1))
            for ref in ['1706.03762', '2001.00001']:
                row = {f: 0.0 for f in trainer.FEATURES}
                row.update(arxiv_id=pid, citation_key='synthetic', ref_arxiv_id=ref,
                           groundtruth_arxiv_id='1706.03762', label=int(ref == '1706.03762'),
                           partition='train', doi_match=1.0, title_levenshtein=0.8)
                rows.append(row)
        path = tmp_path / ('range_' + ran[1:]) / 'dataset_pairs.parquet'
        path.parent.mkdir()
        pq.write_table(pa.Table.from_pylist(rows), path)
        paths[ran] = path.resolve()
    split = tmp_path / 'split.csv'
    with split.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(split_rows[0]))
        writer.writeheader()
        writer.writerows(split_rows)
    sizes = {r: p.stat().st_size for r, p in paths.items()}
    monkeypatch.setattr(prepare, 'SIZE_EXPECTED', sizes)
    manifest = {
        'status': 'PASS', 'protocol_id': PROTOCOL, 'publication_count': 6,
        'split_csv_sha256': digest(split),
        'global_holdouts': {'test': ['2604.01323', '2603.18656'],
                            'valid': ['2604.00125', '2604.03553']},
        'global_query_counts': {'train': 2, 'valid': 2, 'test': 2},
        'sources': {r: {'size_bytes': sizes[r], 'sha256': digest(p)} for r, p in paths.items()},
    }
    manifest_path = tmp_path / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    output = tmp_path / 'prepared'
    argv = ['prepare', '--split', str(split), '--manifest', str(manifest_path),
            '--out-dir', str(output), '--batch-size', '1']
    for r, p in paths.items():
        argv += ['--r' + r[1:], str(p)]
    monkeypatch.setattr(sys, 'argv', argv)
    return paths, manifest, manifest_path, output


def test_prepare_rejects_same_size_corruption_before_any_output(tiny_snapshot):
    paths, _, _, output = tiny_snapshot
    p = paths['R5']
    data = bytearray(p.read_bytes())
    data[len(data) // 2] ^= 1
    p.write_bytes(data)
    with pytest.raises(ValueError, match='R5 source SHA256'):
        prepare.main()
    assert not output.exists()


def test_prepare_requires_a_frozen_hash_for_every_range(tiny_snapshot):
    _, manifest, path, output = tiny_snapshot
    del manifest['sources']['R3']['sha256']
    path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError, match='R3 missing or invalid frozen SHA256'):
        prepare.main()
    assert not output.exists()


def test_check_only_accepts_existing_output_without_writing(tiny_snapshot, monkeypatch):
    paths, _, _, output = tiny_snapshot
    output.mkdir()
    sentinel = output / 'keep.txt'
    sentinel.write_text('locked', encoding='utf-8')
    hashes = {p: digest(p) for p in paths.values()}
    monkeypatch.setattr(sys, 'argv', sys.argv + ['--check-only'])
    prepare.main()
    assert list(output.iterdir()) == [sentinel]
    assert sentinel.read_text() == 'locked'
    assert hashes == {p: digest(p) for p in paths.values()}


def test_prepare_roundtrip_preserves_pairs_and_labels_across_batches(tiny_snapshot):
    paths, _, _, output = tiny_snapshot
    hashes = {p: digest(p) for p in paths.values()}
    prepare.main()
    report = json.loads((output / 'global5_prepared_manifest.json').read_text())
    assert report['all_pairs'] == 12
    assert report['all_queries'] == 6
    originals = pd.concat([pq.read_table(p).to_pandas() for p in paths.values()])
    columns = list(prepare.META + prepare.FEATURES)
    key = ['arxiv_id', 'citation_key', 'ref_arxiv_id']
    actual = []
    for part in ['train', 'valid', 'test']:
        frame = pq.read_table(output / f'{part}_pairs.parquet').to_pandas()
        assert len(frame) == 4
        assert frame['partition'].eq(part).all()
        assert 'doi_match' not in frame
        actual.append(frame)
    pd.testing.assert_frame_equal(
        pd.concat(actual)[columns].sort_values(key).reset_index(drop=True),
        originals[columns].sort_values(key).reset_index(drop=True),
    )
    assert hashes == {p: digest(p) for p in paths.values()}
    with pytest.raises(ValueError, match='Refusing to overwrite'):
        prepare.main()


def test_feature_order_and_primary_are_unchanged():
    lock = json.loads((ROOT / 'submission/m3_ml/model_lock.json').read_text())
    assert len(trainer.FEATURES) == 13
    assert 'doi_match' not in trainer.FEATURES
    assert list(prepare.FEATURES) == trainer.FEATURES == exporter.FEATURES == lock['features']
    assert trainer.PRIMARY == lock['primary'] == 'LR13'
    assert exporter.evaluate_models is trainer.evaluate_models
    assert exporter.sha is trainer.sha
    assert exporter.require is trainer.require


class SyntheticBinaryModel:
    def predict_proba(self, values):
        import numpy as np
        score = np.asarray(values)[:, 0]
        return np.column_stack((1 - score, score))


def test_streaming_export_keeps_stable_ties_schema_and_padding(tiny_snapshot):
    paths, manifest, _, prepared = tiny_snapshot
    hashes = {p: digest(p) for p in paths.values()}
    prepare.main()
    dp = json.loads((prepared / 'global5_prepared_manifest.json').read_text())
    args = SimpleNamespace(prepared_dir=prepared, out_dir=prepared.parent / 'predictions',
                           split=Path(sys.argv[sys.argv.index('--split') + 1]), batch_size=1)
    lock = {'models': {'LR13': {'sha256': 'a' * 64}}}
    exporter.export_predictions(args, dp, lock, manifest, {'LR13': SyntheticBinaryModel()})
    pf = pq.ParquetFile(args.out_dir / 'predictions.parquet')
    assert pf.metadata.num_rows == 6
    assert pf.schema_arrow.names == exporter.SCHEMA_COLS
    assert pa.types.is_dictionary(pf.schema_arrow.field('partition').type)
    assert not pf.schema_arrow.field('arxiv_id').nullable
    assert pf.schema_arrow.field('groundtruth_arxiv_id').nullable
    for row in pf.read().to_pylist():
        assert row['cand_1'] == '1706.03762'
        assert row['cand_2'] == '2001.00001'
        assert all(row[f'cand_{i}'] is None for i in [3, 4, 5])
    assert hashes == {p: digest(p) for p in paths.values()}


def test_model_lock_rejects_changed_model_before_deserialization(tiny_snapshot, monkeypatch):
    import joblib
    _, manifest, manifest_path, prepared = tiny_snapshot
    prepare.main()
    dp = json.loads((prepared / 'global5_prepared_manifest.json').read_text())
    models = prepared.parent / 'models'
    models.mkdir()
    (models / 'lr.joblib').write_bytes(b'never deserialize this fixture')
    (models / 'gb.joblib').write_bytes(b'never deserialize this fixture')
    lock = dict(status='PASS', protocol='M3_GLOBAL5_LR13_PRIMARY_BEFORE_TEST_v1',
                primary='LR13', test_was_not_opened=True,
                global5_split_csv_sha256=manifest['split_csv_sha256'],
                train_sha256=dp['partition']['train']['sha256'],
                valid_sha256=dp['partition']['valid']['sha256'],
                models={'LR13': {'path': 'lr.joblib', 'sha256': 'a' * 64},
                        'LGBM13': {'path': 'gb.joblib', 'sha256': 'b' * 64}})
    (models / 'global5_pretest_model_lock.json').write_text(json.dumps(lock))
    def forbidden(*args, **kwargs):
        raise AssertionError('Must verify lock before loading any model')
    monkeypatch.setattr(joblib, 'load', forbidden)
    output = prepared.parent / 'must_not_exist'
    split = Path(sys.argv[sys.argv.index('--split') + 1])
    with pytest.raises(ValueError, match='LR13 model changed'):
        exporter.guard(prepared, models, split, manifest_path, 'test', output)
    assert not output.exists()


@pytest.mark.parametrize('corrupt_source', [False, True])
def test_audit_portable_source_root_and_read_only_failure(tiny_snapshot, monkeypatch, corrupt_source):
    paths, manifest, manifest_path, prepared = tiny_snapshot
    prepare.main()
    dp = json.loads((prepared / 'global5_prepared_manifest.json').read_text())
    manifest['all_source_queries'] = 6
    for ran in paths:
        manifest['sources'][ran]['path'] = '/historical/machine/unavailable.parquet'
    manifest_path.write_text(json.dumps(manifest))
    root = prepared.parent
    models = root / 'models'
    models.mkdir()
    saved = {}
    for name in ['LR13', 'LGBM13']:
        file = models / (name + '.joblib')
        file.write_bytes(b'fixture: never deserialize or train')
        saved[name] = {'path': file.name, 'sha256': digest(file)}
    lock = dict(status='PASS', primary='LR13', test_was_not_opened=True,
                train_sha256=dp['partition']['train']['sha256'],
                valid_sha256=dp['partition']['valid']['sha256'],
                global5_split_csv_sha256=manifest['split_csv_sha256'], models=saved)
    (models / 'global5_pretest_model_lock.json').write_text(json.dumps(lock))
    test_dir = root / 'test_report'
    test_dir.mkdir()
    (test_dir / 'global5_test_metrics.json').write_text(json.dumps(dict(
        status='PASS', primary='LR13', test_decision_tuning=False,
        test_sha256=dp['partition']['test']['sha256'])))
    split = Path(sys.argv[sys.argv.index('--split') + 1])
    args = SimpleNamespace(prepared_dir=prepared, out_dir=root / 'predictions',
                           split=split, batch_size=1)
    exporter.export_predictions(args, dp, lock, manifest, {'LR13': SyntheticBinaryModel()})
    if corrupt_source:
        data = bytearray(paths['R5'].read_bytes())
        data[0] ^= 1
        paths['R5'].write_bytes(data)
    report = root / 'audit'
    monkeypatch.setattr(sys, 'argv', ['audit', '--repo', str(root),
        '--prepared-dir', str(prepared), '--model-dir', str(models),
        '--test-dir', str(test_dir), '--pred-dir', str(args.out_dir),
        '--report-dir', str(report), '--split', str(split),
        '--manifest', str(manifest_path), '--source-dir', str(root)])
    if corrupt_source:
        with pytest.raises(RuntimeError, match='R5 raw'):
            auditor.main()
        assert not report.exists()
    else:
        auditor.main()
        result = json.loads((report / 'HANDOFF_GLOBAL5_V2.json').read_text())
        assert result['status'] == 'PASS' and result['predictions_rows'] == 6
        assert result['no_training'] and result['no_test_mrr_recomputed']
    assert all(digest(models / item['path']) == item['sha256'] for item in saved.values())


def test_frozen_evidence_consistency_without_scoring_test():
    base = ROOT / 'submission/m3_ml'
    prepared = json.loads((base / 'prepared_manifest.json').read_text())
    lock = json.loads((base / 'model_lock.json').read_text())
    test = json.loads((base / 'test_metrics.json').read_text())
    pred = json.loads((base / 'predictions_manifest.json').read_text())
    audit = json.loads((base / 'handoff_audit.json').read_text())
    split = ROOT / 'configs/m3_ml'
    manifest = json.loads((split / 'split_manifest.json').read_text())
    assert digest(split / 'publication_split.csv') == manifest['split_csv_sha256']
    assert all(x['status'] == 'PASS' for x in [prepared, lock, test, pred, audit])
    assert lock['train_pairs'] == prepared['partition']['train']['pairs'] == 23_392_306
    assert pred['predictions_rows'] == audit['predictions_rows'] == manifest['all_source_queries'] == 795_725
    assert lock['models']['LR13']['sha256'] == pred['model_sha256']
    assert test['test_sha256'] == prepared['partition']['test']['sha256']
    assert pred['predictions_sha256'] == audit['predictions_sha256']
    assert test['by_method']['LR13']['queries'] == 54
    assert test['by_method']['LR13']['mrr_at_5_all'] == pytest.approx(0.8333333333333334)
    assert manifest['source_label_unverified_new_publications'] == 120


@pytest.mark.parametrize('entry', [
    ['-m', 'src.m3_matching.ml.audit'],
    ['-m', 'src.m3_matching.ml.prepare'],
    ['-m', 'src.m3_matching.ml.train_validate'],
    ['-m', 'src.m3_matching.ml.evaluate_export'],
    ['src/m3_matching/ml/evaluate_export.py'],
])
def test_real_cli_import_and_help(entry):
    result = subprocess.run([sys.executable, '-B'] + entry + ['--help'],
                            cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert '--' in result.stdout


POWERSHELL = shutil.which('powershell.exe')


def run_ps(script, *args):
    # Process-scoped policy only; does not change machine/user policy.
    return subprocess.run([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass',
                           '-File', str(script), *args],
                          capture_output=True, text=True, errors='replace')


@pytest.mark.skipif(POWERSHELL is None, reason='Windows PowerShell not available')
def test_all_dry_run_is_exact_pipeline_without_freeze(tmp_path):
    script = tmp_path / 'run.ps1'
    shutil.copyfile(ROOT / 'run_m3_ml.ps1', script)
    result = run_ps(script, '-Phase', 'all', '-RunId', 'contract', '-DryRun')
    assert result.returncode == 0, result.stderr
    commands = [json.loads(line.split('] ', 1)[1]) for line in result.stdout.splitlines()
                if line.startswith('[DRY-RUN] ')]
    assert len(commands) == 5
    assert commands[0][2] == 'src.m3_matching.ml.prepare'
    assert commands[1][2] == 'src.m3_matching.ml.train_validate'
    assert commands[2][commands[2].index('--phase') + 1] == 'test'
    assert commands[3][commands[3].index('--phase') + 1] == 'export'
    assert commands[4][2] == 'src.m3_matching.ml.audit'
    assert not any('FREEZE_INPUTS' in token for command in commands for token in command)
    assert not (tmp_path / 'outputs').exists()


@pytest.mark.skipif(POWERSHELL is None, reason='Windows PowerShell not available')
def test_removed_freeze_phase_is_rejected_without_running_python(tmp_path):
    script = tmp_path / 'run.ps1'
    shutil.copyfile(ROOT / 'run_m3_ml.ps1', script)
    result = run_ps(script, '-Phase', 'freeze', '-DryRun')
    assert result.returncode != 0
    assert 'freeze' in result.stderr
    assert '[DRY-RUN]' not in result.stdout
    assert not (tmp_path / 'outputs').exists()


@pytest.mark.skipif(POWERSHELL is None, reason='Windows PowerShell not available')
@pytest.mark.parametrize('existing', ['prepared', 'models', 'test', 'predictions', 'audit'])
def test_all_refuses_any_existing_output_before_running_python(tmp_path, existing):
    script = tmp_path / 'run.ps1'
    shutil.copyfile(ROOT / 'run_m3_ml.ps1', script)
    config = tmp_path / 'configs/m3_ml'
    config.mkdir(parents=True)
    (config / 'publication_split.csv').write_text('frozen')
    (config / 'split_manifest.json').write_text('{}')
    target = tmp_path / f'outputs/m3_ml/contract/{existing}'
    target.mkdir(parents=True)
    sentinel = target / 'keep.txt'
    sentinel.write_text('unchanged')
    result = run_ps(script, '-Phase', 'all', '-RunId', 'contract',
                    '-PythonExe', 'must-not-start-python')
    assert result.returncode != 0
    assert 'Refusing to overwrite existing output' in result.stderr
    assert sentinel.read_text() == 'unchanged'
    assert len(list((tmp_path / 'outputs').iterdir())) == 1
