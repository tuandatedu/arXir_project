#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only QA of M3 model/test/predictions files.
Checks official MRR@5 from saved query reports without fitting or scoring pairs.
Also verifies report provenance, SHA256, schema, uniqueness and Top-5.
"""
from __future__ import annotations
import argparse,collections,csv,hashlib,json
from pathlib import Path
if not __package__:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from src.m3_matching.ml_v3.verify_metrics import verify_metrics

SCHEMA=['arxiv_id','partition','citation_key','groundtruth_arxiv_id',
        'cand_1','cand_2','cand_3','cand_4','cand_5']

def require(value, message):
    if not value:raise RuntimeError('[FAIL] '+message)

def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for ch in iter(lambda:f.read(4194304),b''):h.update(ch)
    return h.hexdigest()

def read(path):
    require(Path(path).is_file(),f'Missing {path}')
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path,default=Path('.'))
    p.add_argument('--prepared-dir',type=Path,default=Path('outputs/m3_ml/final/prepared'))
    p.add_argument('--model-dir',type=Path,default=Path('outputs/m3_ml/final/models'))
    p.add_argument('--test-dir',type=Path,default=Path('outputs/m3_ml/final/test'))
    p.add_argument('--pred-dir',type=Path,default=Path('outputs/m3_ml/final/predictions'))
    p.add_argument('--report-dir',type=Path,default=Path('outputs/m3_ml/final/audit'))
    p.add_argument('--split',type=Path,default=Path('configs/m3_ml/publication_split.csv'))
    p.add_argument('--manifest',type=Path,default=Path('configs/m3_ml/split_manifest.json'))
    p.add_argument('--source-dir',type=Path,help='Portable root containing range_1 through range_5; overrides historical absolute paths')
    a=p.parse_args();r=a.repo.resolve()
    def path(x):return (r/x).resolve()
    prep,models,test,preds,report=map(path,[a.prepared_dir,a.model_dir,a.test_dir,a.pred_dir,a.report_dir])
    require(not report.exists(),'Refusing to overwrite existing audit output')
    cfg=path(a.manifest)
    split=path(a.split)
    sm=read(cfg)
    require(sm['status']=='PASS' and sm['protocol_id']=='M3_GLOBAL5_PUBLICATION_SPLIT_K5_V3_2026-12-03',
            'Wrong V2 split manifest')
    require(digest(split)==sm['split_csv_sha256'],'Frozen V3 split CSV changed')
    require(sm.get('holdout_k')==5 and all(len(sm['global_holdouts'][p])==10 for p in ('valid','test')),'Wrong k=5 holdout')
    with split.open(encoding='utf-8-sig',newline='') as fh:
        ledger=list(csv.DictReader(fh))
    for part in ('valid','test'):
        group=[r for r in ledger if r['partition']==part]
        require(len(group)==10 and collections.Counter(r['label_source'] for r in group)=={'manual':5,'auto':5},'Incorrect holdout composition')
        require({r['arxiv_id'] for r in group}==set(sm['global_holdouts'][part]),'Holdout IDs mismatch')
        require(all(r['old_partition']=='train' for r in group),'Old per-Range Valid/Test was reused')
        require(collections.Counter((r['range'],r['label_source']) for r in group)=={(f'R{i}',source):1 for i in range(1,6) for source in ('manual','auto')},'Per-Range holdout composition mismatch')
    dp=read(prep/'global5_prepared_manifest.json')
    ml=read(models/'global5_pretest_model_lock.json')
    te=read(test/'global5_test_metrics.json')
    pr=read(preds/'global5_predictions_manifest.json')
    require(dp['status']=='PASS' and ml['status']=='PASS' and te['status']=='PASS' and pr['status']=='PASS',
            'A frozen report has non-PASS status')
    require(dp['split_protocol']==sm['protocol_id'],'Wrong data split protocol')
    require(dp['split_csv_sha256']==sm['split_csv_sha256']==ml['global5_split_csv_sha256']==pr['split_csv_sha256'],
            'Frozen split not identical across data/model/predictions')
    require(ml['primary']=='LR13' and pr['primary']=='LR13' and te['primary']=='LR13',
            'Unexpected model primary')
    require(ml['test_was_not_opened'] is True and te['test_decision_tuning'] is False,
            'Test tuning risk: pre-Test lock or Test declaration invalid')
    require(ml['train_sha256']==dp['partition']['train']['sha256'] and
            ml['valid_sha256']==dp['partition']['valid']['sha256'],
            'Model lock uses different training or validation')
    require(te['test_sha256']==dp['partition']['test']['sha256'],
            'Test report references different Test data')
    verify_metrics(models,test,split,sm)
    require(pr['model_sha256']==ml['models']['LR13']['sha256'],
            'Predictions not from frozen LR13')
    require(pr['prepared_manifest']==dp['partition'],
            'Predictions manifest references different prepared data')
    for part in ('train','valid','test'):
        f=prep/f'{part}_pairs.parquet'
        require(f.is_file() and digest(f)==dp['partition'][part]['sha256'],
                f'{part} Parquet SHA256 mismatch')
    for key in ('LR13','LGBM13'):
        ff=models/ml['models'][key]['path']
        require(ff.is_file() and digest(ff)==ml['models'][key]['sha256'],
                f'{key} saved model checksum mismatch')
    for ran,record in sm['sources'].items():
        f=path(a.source_dir/('range_'+ran[1:])/'dataset_pairs.parquet') if a.source_dir else Path(record['path'])
        require(f.is_file() and f.stat().st_size==record['size_bytes'] and digest(f)==record['sha256'],
                f'{ran} raw latest Drive source changed since V2 freeze')
    f=preds/'predictions.parquet'
    require(f.is_file() and digest(f)==pr['predictions_sha256'],
            'Predictions SHA256 mismatch')
    import pyarrow.parquet as pq
    pf=pq.ParquetFile(f)
    require(pf.schema_arrow.names==SCHEMA,'Wrong 9-column predictions schema/order')
    require(pf.metadata.num_rows==sm['all_source_queries']==pr['predictions_rows'],
            'Wrong total query rows')
    counts=collections.Counter();pub_parts={};seen=set();outside=0
    for rb in pf.iter_batches(batch_size=100000,columns=SCHEMA):
        d=rb.to_pydict()
        n=len(d['arxiv_id'])
        for i in range(n):
            pub=d['arxiv_id'][i];part=d['partition'][i];key=d['citation_key'][i]
            require(part in ('train','valid','test') and pub and key,'Invalid query keys or partition')
            q=(pub,key)
            require(q not in seen,f'Duplicate predictions query {q}')
            seen.add(q)
            if pub in pub_parts:require(pub_parts[pub]==part,f'Publication crosses splits {pub}')
            pub_parts[pub]=part
            cand=[d[f'cand_{j}'][i] for j in range(1,6)]
            values=[c for c in cand if c is not None]
            require(len(values)==len(set(values)),f'Duplicate candidates for {q}')
            require(all(isinstance(v,str) and v.strip() for v in values),f'Bad candidate for {q}')
            require(values==cand[:len(values)],f'Non-null candidate after padding in {q}')
            counts[part]+=1
        print(f'[SCAN] {len(seen):,}/{pf.metadata.num_rows:,}',flush=True)
    expected={p:int(dp['partition'][p]['queries']) for p in ('train','valid','test')}
    require(dict(counts)==expected,'Wrong partition query counts')
    require(dict(pr['partition_query_counts'])==expected,'Manifest counts differ from Parquet')
    with (preds/'known_gt_outside_pool.csv').open(encoding='utf-8-sig',newline='') as fh:
        outside_rows=list(csv.DictReader(fh))
    require(len(outside_rows)==pr['known_gt_outside_pool_count'],
            'Known GT out-of-pool CSV count differs from report')
    require(len(pub_parts)==sm['publication_count'],
            'Unexpected distinct publication count')
    report.mkdir(parents=True,exist_ok=False)
    result={'status':'PASS','scope':'Global5 V3 k=5','source_sha256':{r:m['sha256'] for r,m in sm['sources'].items()},
            'primary':'LR13','split_csv_sha256':sm['split_csv_sha256'],
            'predictions_sha256':pr['predictions_sha256'],'predictions_rows':len(seen),
            'partition_counts':expected,'publications':len(pub_parts),
            'known_gt_outside_pool_count':len(outside_rows),
            'no_training':True,'no_test_mrr_recomputed':True,'official_mrr_report_verified':True,
            'caveat':'k=5 publication-level holdouts; prior per-Range/Global5 Valid/Test excluded. New Test pubs were in V2 Train, so NOT historically untouched; examine other local experiments.'}
    (report/'HANDOFF_GLOBAL5_V3_K5.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('[SUCCESS] M3 ML SHA, schema, unique queries, partition split and provenance verified',flush=True)

if __name__=='__main__':main()
