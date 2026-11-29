#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M3 Range 1 v2 -- preflight, train/validate, locked test, labelled-only preview.

Run from an environment with numpy, pandas, pyarrow, scikit-learn, lightgbm, joblib.
This is an independent Range-1 experiment. It never changes source files and never
replaces the frozen Global5 experiment. Final M3 predictions still require full
BibTeX coverage (including manual unknown entries), so the test preview is NOT
submission-ready. See the accompanying M3 audit report.

Examples (PowerShell):
 python M3_RANGE1_V2_MODEL.py preflight --data-dir data/range_1/prepared_dataset --out-dir outputs/r1v2_preflight
 python M3_RANGE1_V2_MODEL.py train --data-dir data/range_1/prepared_dataset --preflight-dir outputs/r1v2_preflight --out-dir outputs/r1v2_train
 python M3_RANGE1_V2_MODEL.py test --data-dir data/range_1/prepared_dataset --preflight-dir outputs/r1v2_preflight --model-dir outputs/r1v2_train --out-dir outputs/r1v2_test
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from datetime import datetime, timezone

FEATURES = [
    'title_levenshtein', 'title_token_sort', 'title_token_set',
    'title_jaccard', 'title_exact', 'title_len_diff_ratio',
    'author_jaccard', 'author_first_match', 'author_any_match',
    'year_diff', 'year_exact', 'year_missing', 'cite_count',
]
META = ['arxiv_id', 'citation_key', 'ref_arxiv_id', 'groundtruth_arxiv_id', 'label']
METHODS = ('B1', 'B2', 'LR13', 'LGBM13')
PRIMARY = 'LR13'   # Selected BEFORE evaluating Test; unchanged from Global5-v1 protocol.
SPLITS = ('train', 'valid', 'test')


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as fh:
        for block in iter(lambda: fh.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def save_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def ensure_new_dir(path):
    path = Path(path)
    require(not path.exists(), f'Output already exists; refusing overwrite: {path}')
    path.mkdir(parents=True)
    return path


def paths_from_data(root):
    root = Path(root)
    paths = {p: root / f'{p}_pairs.parquet' for p in SPLITS}
    report = root / 'dataset_report.json'
    require(report.is_file(), f'Missing dataset_report.json: {report}')
    require(all(v.is_file() for v in paths.values()), 'Missing train/valid/test_pairs.parquet')
    return paths, report


def preflight(args):
    import numpy as np
    import pyarrow.parquet as pq
    paths, reportpath = paths_from_data(args.data_dir)
    report = json.loads(reportpath.read_text(encoding='utf-8-sig'))
    require(report['automatic_labeling_complete'] is True, 'Automatic coverage incomplete')
    require(report['query_totals']['queries_with_pairs'] == 142240, 'Unexpected R1 labelled query count')
    require(report['evaluation_scope']['by_partition']['test']['queries_labeled'] == 81, 'Unexpected R1 Test Q')
    require(report['evaluation_scope']['by_partition']['valid']['queries_labeled'] == 52, 'Unexpected R1 Valid Q')
    manifest = {
        'status': 'PASS', 'protocol': 'M3_RANGE1_V2_2026-11-27',
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'primary_predeclared': PRIMARY, 'features': FEATURES,
        'report_sha256': digest(reportpath), 'report_filename': reportpath.name,
        'split': {}, 'note': 'Source data read-only; model/test not opened during preflight',
    }
    for part, path in paths.items():
        pf = pq.ParquetFile(path)
        cols = set(pf.schema_arrow.names)
        missing = (set(FEATURES) | set(META) | {'partition', 'doi_match'}) - cols
        require(not missing, f'{part} missing columns: {sorted(missing)}')
        expected = int(report['pairs'][part]['total'])
        require(pf.metadata.num_rows == expected, f'{part} rows mismatch report: {pf.metadata.num_rows} != {expected}')
        summary = {'sha256': digest(path), 'bytes': path.stat().st_size, 'pairs': expected,
                   'reported_positive': int(report['pairs'][part]['positive']),
                   'reported_labeled_queries': int(report['evaluation_scope']['by_partition'][part]['queries_labeled'])}
        if args.deep:
            pos = 0
            seen = set()
            # Full scan checks label correctness and every model feature is finite.
            for batch in pf.iter_batches(batch_size=75000, columns=META + FEATURES + ['partition']):
                t = batch.to_pandas()
                assert len(t)
                require(t['partition'].eq(part).all(), f'{part}: wrong partition value')
                require(t['label'].isin([0, 1]).all(), f'{part}: label outside 0/1')
                gt = t['groundtruth_arxiv_id'].notna()
                expect_y = (gt & t['ref_arxiv_id'].eq(t['groundtruth_arxiv_id'])).astype(int)
                require((expect_y == t['label']).all(), f'{part}: candidate label != (ref == GT)')
                v = t[FEATURES].to_numpy(dtype=np.float64)
                require(np.isfinite(v).all(), f'{part}: nonfinite numeric features')
                pos += int(t['label'].sum())
                seen.update(zip(t['arxiv_id'], t['citation_key']))
            require(pos == summary['reported_positive'], f'{part}: positives mismatch')
            require(len(seen) == summary['reported_labeled_queries'], f'{part}: query count mismatch')
            summary.update(deep_scanned=True, verified_positive=pos, verified_queries=len(seen))
        manifest['split'][part] = summary
        print(f"[PASS] {part}: {expected:,} pairs / {summary['reported_labeled_queries']:,} labelled queries")
    out = ensure_new_dir(args.out_dir)
    save_json(out/'range1_v2_preflight.json', manifest)
    print(f'[SUCCESS] {out / "range1_v2_preflight.json"}')


def load_preflight(args):
    path = Path(args.preflight_dir)/'range1_v2_preflight.json'
    require(path.is_file(), 'Missing Range1 preflight manifest')
    m = json.loads(path.read_text(encoding='utf-8'))
    require(m['status'] == 'PASS' and m['protocol'] == 'M3_RANGE1_V2_2026-11-27', 'Unexpected manifest version')
    require(m['primary_predeclared'] == PRIMARY and m['features'] == FEATURES, 'Preflight model contract differs')
    paths, reportpath = paths_from_data(args.data_dir)
    require(digest(reportpath) == m['report_sha256'], 'Data report changed since preflight')
    return m, paths


def rank_evaluate(frame, models):
    import numpy as np
    import pandas as pd
    require(len(frame)>0, 'Empty evaluation pairs')
    x64 = frame[FEATURES].to_numpy(dtype=np.float64)
    x32 = frame[FEATURES].to_numpy(dtype=np.float32)
    scores = {
        'B1': frame['title_levenshtein'].to_numpy(dtype=np.float64),
        'B2': (0.7*frame['title_levenshtein'] + 0.2*frame['author_jaccard'] + 0.1*frame['year_exact']).to_numpy(dtype=np.float64),
        'LR13': models['LR13'].predict_proba(x64)[:,1],
        'LGBM13': models['LGBM13'].predict_proba(pd.DataFrame(x32, columns=FEATURES))[:,1],
    }
    for m, x in scores.items():
        require(np.isfinite(x).all(), f'{m} nonfinite scores')
    queries, top5 = [], []
    for (pid,key), inds in frame.groupby(['arxiv_id','citation_key'], sort=True).indices.items():
        group = frame.iloc[inds]
        refs = group['ref_arxiv_id'].astype(str).to_numpy()
        require(len(refs) == len(set(refs)), f'Duplicate candidate {pid}/{key}')
        y = group['label'].to_numpy(dtype=int)
        require(np.isin(y, [0,1]).all() and int(y.sum()) <= 1, f'Bad labels {pid}/{key}')
        gt_raw = group['groundtruth_arxiv_id'].dropna().astype(str).unique()
        require(len(gt_raw)<=1, f'Mixed GT {pid}/{key}')
        gt = gt_raw[0] if len(gt_raw) else None
        require(all(int(y[i]) == int(gt is not None and refs[i] == gt) for i in range(len(refs))), f'GT mismatch {pid}/{key}')
        item = {'arxiv_id':pid, 'citation_key':key, 'groundtruth_arxiv_id':gt,
                'positive':int(y.sum()), 'known_gt_outside_pool':int(gt is not None and y.sum()==0)}
        for method in METHODS:
            ranked = np.argsort(-scores[method][inds], kind='stable')
            positions = np.flatnonzero(y[ranked]==1)
            r = int(positions[0])+1 if len(positions) else None
            item[method+'_rr_at_5'] = 1./r if r is not None and r<=5 else 0.0
            item[method+'_rank'] = r
            for k,j in enumerate(ranked[:5],1):
                top5.append({'method':method,'arxiv_id':pid,'citation_key':key,'rank':k,
                             'ref_arxiv_id':str(refs[j]),'score':float(scores[method][inds[j]]),'label':int(y[j])})
        queries.append(item)
    summary = {}
    for method in METHODS:
        vals=[item[method+'_rr_at_5'] for item in queries]
        pos=[item for item in queries if item['positive']==1]
        summary[method] = {'queries':len(queries),'positive_queries':len(pos),
                           'null_gt_queries':sum(q['groundtruth_arxiv_id'] is None for q in queries),
                           'outside_gt_queries':sum(q['known_gt_outside_pool'] for q in queries),
                           'mrr_at_5_labeled':math.fsum(vals)/len(vals),
                           'mrr_at_5_positive_only_diagnostic':(math.fsum(q[method+'_rr_at_5'] for q in pos)/len(pos)) if pos else None}
    return summary, queries, top5


def write_csv(path, rows):
    if not rows:return
    with Path(path).open('x', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader();w.writerows(rows)


def train(args):
    import numpy as np
    import pandas as pd
    import pyarrow.parquet as pq
    import joblib
    from sklearn.preprocessing import StandardScaler
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from lightgbm import LGBMClassifier

    manifest, paths = load_preflight(args)
    for part in ('train','valid'):
        require(digest(paths[part])==manifest['split'][part]['sha256'],f'{part} changed since preflight')
    require(args.num_threads>=1, 'num_threads must be >=1')
    # No test pair dataset opened here; Test only in the separate locked phase.
    out = ensure_new_dir(args.out_dir)
    pf = pq.ParquetFile(paths['train'])
    n = pf.metadata.num_rows
    xm = np.memmap(out/'train_memmap.f32', dtype=np.float32, mode='w+', shape=(n,len(FEATURES)))
    ym = np.memmap(out/'train_labels.i8',dtype=np.int8, mode='w+',shape=(n,))
    scaler = StandardScaler()
    idx=0
    for batch in pf.iter_batches(batch_size=100000,columns=FEATURES+['label']):
        d = batch.to_pandas()
        X = d[FEATURES].to_numpy(dtype=np.float32,copy=True)
        y = d['label'].to_numpy(dtype=np.int8)
        require(np.isfinite(X).all() and np.isin(y,[0,1]).all(),'Invalid training data')
        end=idx+len(d)
        xm[idx:end]=X;ym[idx:end]=y;scaler.partial_fit(X)
        idx=end
    require(idx==n and set(np.unique(ym))=={0,1},'Train data count/classes invalid')
    xm.flush();ym.flush()
    gb=LGBMClassifier(boosting_type='gbdt',objective='binary',n_estimators=300,learning_rate=0.05,
                      num_leaves=31,min_child_samples=100,reg_lambda=1.0,random_state=42,
                      n_jobs=args.num_threads,deterministic=True,force_col_wise=True,verbosity=-1)
    gb.fit(xm,ym,feature_name=FEATURES)
    joblib.dump({'model':gb,'features':FEATURES},out/'lgbm13_model.joblib')
    for start in range(0,n,100000):
        stop=min(start+100000,n)
        xm[start:stop] = scaler.transform(xm[start:stop])
    xm.flush()
    lr=LogisticRegression(solver='lbfgs',max_iter=1000,class_weight=None,random_state=42)
    lr.fit(xm,ym)
    lr_pipeline=Pipeline([('standardscaler',scaler),('logisticregression',lr)])
    joblib.dump({'pipeline':lr_pipeline,'features':FEATURES},out/'lr13_model.joblib')
    del xm,ym
    (out/'train_memmap.f32').unlink();(out/'train_labels.i8').unlink()
    valid = pd.read_parquet(paths['valid'],columns=META+FEATURES)
    results, rows, top = rank_evaluate(valid,{'LR13':lr_pipeline,'LGBM13':gb})
    require(len(rows)==manifest['split']['valid']['reported_labeled_queries'],'Validation query count changed')
    write_csv(out/'validation_query_metrics.csv', rows)
    write_csv(out/'validation_top5.csv', top)
    model_files={'LR13':'lr13_model.joblib','LGBM13':'lgbm13_model.joblib'}
    locked={'status':'PASS','protocol':manifest['protocol'],'primary':PRIMARY,'features':FEATURES,
            'validation':results,'test_not_opened_by_train':True,
            'preflight_manifest_sha256':digest(Path(args.preflight_dir)/'range1_v2_preflight.json'),
            'train_sha256':manifest['split']['train']['sha256'],
            'valid_sha256':manifest['split']['valid']['sha256'],
            'models':{k:{'file':v,'sha256':digest(out/v)} for k,v in model_files.items()},
            'note':'Use LR13 as primary without Test-based model selection. Test is for final audit only.'}
    save_json(out/'range1_v2_pretest_model_lock.json',locked)
    for method,m in results.items():
        print(f'[VALID] {method}: MRR@5={m["mrr_at_5_labeled"]:.6f}; Q={m["queries"]}')
    print('[SUCCESS] Models trained on R1 v2, LR13 PRIMARY locked; Test not opened')


def test(args):
    import pandas as pd
    import joblib
    import pyarrow as pa
    import pyarrow.parquet as pq
    manifest, paths = load_preflight(args)
    lockp = Path(args.model_dir)/'range1_v2_pretest_model_lock.json'
    require(lockp.is_file(), 'Missing locked pre-Test model report')
    lock=json.loads(lockp.read_text(encoding='utf-8'))
    require(lock['status']=='PASS' and lock['protocol']==manifest['protocol'] and lock['primary']==PRIMARY,'Invalid model lock')
    require(lock['preflight_manifest_sha256']==digest(Path(args.preflight_dir)/'range1_v2_preflight.json'),'Changed preflight')
    require(lock['train_sha256']==manifest['split']['train']['sha256'] and lock['valid_sha256']==manifest['split']['valid']['sha256'],'Train/Valid mismatch')
    require(digest(paths['test'])==manifest['split']['test']['sha256'], 'Test changed since preflight')
    for part in ('train','valid'):
        require(digest(paths[part])==manifest['split'][part]['sha256'],f'{part} changed since preflight')
    m={}
    for k in ('LR13','LGBM13'):
        info=lock['models'][k];f=Path(args.model_dir)/info['file']
        require(digest(f)==info['sha256'],f'Model {k} changed')
        # Only load model artifacts trained locally by the user's own program.
        obj=joblib.load(f)
        require(obj['features']==FEATURES,'Model features mismatch')
        m[k] = obj['pipeline'] if k=='LR13' else obj['model']
    testdf=pd.read_parquet(paths['test'],columns=META+FEATURES)
    results, rows, top=rank_evaluate(testdf,m)
    expected=manifest['split']['test']['reported_labeled_queries']
    require(len(rows)==expected and expected==81, f'Test query count {len(rows)} != 81')
    require(sum(q['positive'] for q in rows)==56,'Unexpected Test positive count')
    out=ensure_new_dir(args.out_dir)
    write_csv(out/'test_query_metrics.csv', rows)
    write_csv(out/'test_top5.csv', top)
    # Export is only a labeled-query preview; full official submission also needs Manual unknown entries.
    lr_tops={}
    for row in top:
        if row['method'] == PRIMARY:
            lr_tops.setdefault((row['arxiv_id'],row['citation_key']),{})[row['rank']]=row['ref_arxiv_id']
    preview=[]
    for q in rows:
        d={'arxiv_id':q['arxiv_id'],'partition':'test','citation_key':q['citation_key'],
           'groundtruth_arxiv_id':q['groundtruth_arxiv_id']}
        d.update({f'cand_{k}':lr_tops.get((q['arxiv_id'],q['citation_key']),{}).get(k) for k in range(1,6)})
        preview.append(d)
    table=pa.Table.from_pylist(preview)
    pq.write_table(table,out/'test_predictions_LABELED_ONLY_NOT_FINAL.parquet',compression='zstd')
    report={'status':'PASS','protocol':lock['protocol'],'primary':PRIMARY,'test_sha256':digest(paths['test']),
            'model_lock_sha256':digest(lockp),'by_method':results,'test_labeled_queries':len(rows),
            'manual_unknown_not_exported':True,
            'warning':'Test preview (81 labeled queries) is NOT the final predictions table: manual unknown entries of the two participating publications require predictions too.'}
    save_json(out/'range1_v2_test_metrics.json',report)
    for name,r in results.items():print(f'[TEST] {name}: MRR@5={r["mrr_at_5_labeled"]:.6f}; Q={r["queries"]}')
    print('[SUCCESS] One locked Test evaluation; produced labelled-only preview, NOT final M3 predictions.')


def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    sub=p.add_subparsers(dest='phase',required=True)
    for phase in ('preflight','train','test'):
        s=sub.add_parser(phase)
        s.add_argument('--data-dir',type=Path,required=True)
        s.add_argument('--out-dir',type=Path,required=True)
        if phase!='preflight':
            s.add_argument('--preflight-dir',type=Path,required=True)
        if phase=='train':s.add_argument('--num-threads',type=int,default=4)
        if phase=='test':s.add_argument('--model-dir',type=Path,required=True)
        if phase=='preflight':s.add_argument('--deep',action='store_true',help='Full scan of labels/features and query counts')
    a=p.parse_args()
    {'preflight':preflight,'train':train,'test':test}[a.phase](a)

if __name__=='__main__':
    main()
