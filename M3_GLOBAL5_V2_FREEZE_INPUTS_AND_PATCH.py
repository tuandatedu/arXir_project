#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""Freeze current Nov 29 Drive M3 Range1..5, build new publication split, and
write isolated *V2 COPIES* of the repository's existing Global5 prepare/train
scripts. Does not train, fit, read Test scores, or overwrite the old experiment.

The user MUST first download current five dataset_pairs.parquet files from the
Drive folder M3_matching (see accompanying README).

Run (PowerShell, repo root, .venv active):
 python .\M3_GLOBAL5_V2_FREEZE_INPUTS_AND_PATCH.py --repo .

Outputs are NEW only:
 configs/m3_global5_v2/global5_publication_split_v2.csv
 configs/m3_global5_v2/global5_split_manifest_v2.json
 scripts/m3_global5_v2/M3_GLOBAL5_PREPARE_V2.py
 scripts/m3_global5_v2/M3_GLOBAL5_TRAIN_VALIDATE_V2.py

The four holdouts are preserved EXACTLY from the ORIGINAL Global5 pre-Test
publication split, not chosen from performance on the refreshed dataset.
DO NOT treat the new Test as prospectively unseen: earlier versions of these
four source publications have already been evaluated.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, re
from collections import Counter, defaultdict
from pathlib import Path

PROTOCOL = "M3_GLOBAL5_PUBLICATION_SPLIT_PRETRAIN_v2_2026-11-29"
OLD_PROTO = "M3_GLOBAL5_PUBLICATION_SPLIT_PRETRAIN_v1_2026-11-26"
RANGES = {
  "R1": {"size": 41481039, "pairs": 4193485, "queries": 142240,
         "drive_id": "13MCZNZ50xt872vQCLs2-IGZIwGZlTdPK"},
  "R2": {"size": 45986092, "pairs": 4616907, "queries": 164534,
         "drive_id": "1mvQtesxHK4EsrfIEsjPYtmVbpf-Lhlln"},
  "R3": {"size": 48146653, "pairs": 4907963, "queries": 163380,
         "drive_id": "1eROF7VOO8O5YZ4JHSk5PhKV186NoT1Hu"},
  "R4": {"size": 43980254, "pairs": 4472722, "queries": 155029,
         "drive_id": "1pcKTKpothlGJ7SjOpffl3Jhb2uWCJf83"},
  "R5": {"size": 51651944, "pairs": 5233949, "queries": 170542,
         "drive_id": "1AYFE6whHXHABO4Um1pQLq9bQ5r7wkpx"},
}
HOLDOUTS = {
    "valid": ["2604.00125", "2604.03553"],
    "test": ["2604.01323", "2603.18656"],
}
COLS = ["arxiv_id", "range", "partition", "label_source", "old_partition", "labeled_queries"]


def require(ok, message):
    if not ok:
        raise RuntimeError("[FAIL] " + message)


def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(4*1024*1024), b""):
            h.update(block)
    return h.hexdigest()


def write_new(path, content):
    require(not path.exists(),f"Refusing to overwrite: {path}")
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8',newline='') as f:
        f.write(content)
    print('[WROTE]',path,flush=True)


def frozen_reader(paths, old_rows):
    import pandas as pd
    import pyarrow.parquet as pq
    all_pub={}
    input_meta={}
    for ran,src in paths.items():
        cfg=RANGES[ran]
        require(src.is_file(),f"Missing newest Drive source: {src}")
        require(src.stat().st_size==cfg['size'],
                f"{ran}: size {src.stat().st_size} does NOT match latest Drive snapshot ({cfg['size']}). "
                "Download the current dataset_pairs.parquet to the v2 directory; do not use the old Global5 source.")
        pf=pq.ParquetFile(src)
        require(pf.metadata.num_rows==cfg['pairs'],
                f"{ran}: expected {cfg['pairs']:,} candidate pairs; found {pf.metadata.num_rows:,}")
        require({'arxiv_id','citation_key','partition'}.issubset(pf.schema_arrow.names),
                f"{ran} missing columns")
        rows={}   # arxiv_id -> {'old_partition', 'labeled_queries'}
        previous=None
        seen=set()  # only ~800k queries across 5 ranges, for noncontiguous detection
        n_queries=0
        for rb in pf.iter_batches(batch_size=100000,columns=['arxiv_id','citation_key','partition']):
            df=rb.to_pandas()
            require(df.notna().all().all(),f"Null metadata in {ran}")
            starts=df['arxiv_id'].ne(df['arxiv_id'].shift()) | df['citation_key'].ne(df['citation_key'].shift())
            if previous is not None:
                starts.iloc[0]=(df['arxiv_id'].iat[0],df['citation_key'].iat[0])!=previous
            first=df.loc[starts,['arxiv_id','citation_key']]
            for pid,key in first.itertuples(index=False,name=None):
                tup=(str(pid),str(key))
                require(tup not in seen,f"Query not contiguous in {ran}: {tup}")
                seen.add(tup)
            n_queries+=len(first)
            for pub,grp in df.groupby('arxiv_id',sort=False,observed=True):
                pub=str(pub)
                parts=set(map(str,grp['partition'].unique()))
                require(len(parts)==1 and next(iter(parts)) in ('train','valid','test'),
                        f"{ran}: inconsistent per-Range source partition for {pub}")
                part=next(iter(parts))
                old=rows.setdefault(pub,{'old_partition':part,'labeled_queries':0})
                require(old['old_partition']==part,f"{ran}: publication crosses source splits {pub}")
            grouped=first.groupby('arxiv_id',sort=False,observed=True).size()
            for pub,count in grouped.items():
                rows[str(pub)]['labeled_queries']+=int(count)
            previous=(str(df['arxiv_id'].iat[-1]),str(df['citation_key'].iat[-1]))
        require(n_queries==cfg['queries'],
                f"{ran} expected {cfg['queries']:,} resolved queries from current dataset_report.json; found {n_queries:,}")
        for pid,data in rows.items():
            require(pid not in all_pub,f"Cross-Range publication duplicate: {pid}")
            old=old_rows.get(pid)
            source=(old or {}).get('label_source','unverified')
            all_pub[pid]={'arxiv_id':pid,'range':ran,
                          'partition':next((p for p,ids in HOLDOUTS.items() if pid in ids),'train'),
                          'label_source':source,
                          'old_partition':data['old_partition'],
                          'labeled_queries':data['labeled_queries']}
        input_meta[ran]={
            'path':str(src), 'size_bytes':cfg['size'],'pairs':cfg['pairs'],
            'queries':n_queries,'publications':len(rows),'sha256':sha(src),
            'drive_url':f"https://drive.google.com/file/d/{cfg['drive_id']}/view",
        }
        print(f'[PASS] {ran}: {len(rows):,} publications; {n_queries:,} queries; '
              f"{cfg['pairs']:,} pairs; source SHA256 pinned",flush=True)
    require(sum(x['pairs'] for x in input_meta.values())==23425026,
            'Latest five-Range pair total mismatch')
    require(sum(x['queries'] for x in input_meta.values())==795725,
            'Latest five-Range query total mismatch')
    return all_pub,input_meta


def patch_prepare(code):
    require(code.count(OLD_PROTO)>=1,'Prepare source does not contain expected frozen protocol')
    code=code.replace(OLD_PROTO,PROTOCOL)
    pattern=r'(?m)^SIZE_EXPECTED=.*$'
    sizes={k:d['size'] for k,d in RANGES.items()}
    code,n=re.subn(pattern,'SIZE_EXPECTED='+repr(sizes),code)
    require(n==1,'Did not find exactly one SIZE_EXPECTED in old preparer')
    new_urls={k:f"https://drive.google.com/file/d/{d['drive_id']}/view" for k,d in RANGES.items()}
    code,n=re.subn(r'(?s)SOURCE_URLS=\{.*?\}\n\n',
                   'SOURCE_URLS='+repr(new_urls)+'\n\n',code)
    require(n==1,'Did not find source URL dictionary')
    old="len(records)==18523 and len({x['arxiv_id'] for x in records})==18523"
    new="len(records)==int(man['publication_count']) and len({x['arxiv_id'] for x in records})==int(man['publication_count'])"
    require(code.count(old)==1,'Did not find old fixed publication count in preparer')
    code=code.replace(old,new)
    old="part_queries['test']==59 and part_queries['valid']==64 and part_queries['train']==790739"
    new="all(part_queries[p]==int(man['global_query_counts'][p]) for p in ('train','valid','test'))"
    require(code.count(old)==1,'Did not find old fixed query count in preparer')
    code=code.replace(old,new)
    require("man['global_query_counts']" in code and PROTOCOL in code,'V2 prep patch failed')
    return code


def patch_trainer(code):
    require(code.count(OLD_PROTO)==1,'Unexpected V1 protocol in old trainer')
    return code.replace(OLD_PROTO,PROTOCOL)


def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--repo',type=Path,default=Path('.'))
    p.add_argument('--source-dir',type=Path,default=Path('data/m3/global5_input_v2'))
    p.add_argument('--config-dir',type=Path,default=Path('configs/m3_global5_v2'))
    p.add_argument('--scripts-dir',type=Path,default=Path('scripts/m3_global5_v2'))
    args=p.parse_args();repo=args.repo.resolve()
    source=(repo/args.source_dir).resolve()
    config=(repo/args.config_dir).resolve()
    scripts=(repo/args.scripts_dir).resolve()
    require(config!=scripts and not config.is_relative_to(source) and not scripts.is_relative_to(source),
            'Refusing output in source folder')
    outputs=[config/'global5_publication_split_v2.csv', config/'global5_split_manifest_v2.json',
             scripts/'M3_GLOBAL5_PREPARE_V2.py', scripts/'M3_GLOBAL5_TRAIN_VALIDATE_V2.py']
    require(all(not o.exists() for o in outputs),'V2 output exists; run is not allowed to overwrite')
    oldcsv=repo/'configs/m3_global5/global5_publication_split.csv'
    oldman=repo/'configs/m3_global5/global5_split_manifest.json'
    require(oldcsv.is_file() and oldman.is_file(),'Missing previous frozen split CSV/manifest from GitHub M3-model')
    prior=json.loads(oldman.read_text(encoding='utf-8-sig'))
    require(prior.get('status')=='PASS' and prior.get('protocol_id')==OLD_PROTO,
            'Cannot establish provenance of previous pre-test publication split')
    require(prior.get('global_holdouts')==HOLDOUTS,
            'Frozen holdout IDs do not match; refuses to select new Test')
    require(sha(oldcsv)==prior['split_csv_sha256'],'Prior split CSV does not match its manifest SHA256')
    with oldcsv.open(newline='',encoding='utf-8-sig') as f:
        old_rows={r['arxiv_id']:r for r in csv.DictReader(f)}
    src={f'R{i}':source/f'range_{i}/dataset_pairs.parquet' for i in range(1,6)}
    pubs,source_meta=frozen_reader(src,old_rows)
    require(all(pid in pubs for ids in HOLDOUTS.values() for pid in ids),
            'One or more previously frozen Test/Valid source publications missing in new five Range. STOP; do not auto-select a replacement.')
    require(set(HOLDOUTS['test']).isdisjoint(HOLDOUTS['valid']),
            'Test and Valid publications overlap')
    expected_origins={'2604.00125':'manual','2604.03553':'auto',
                      '2604.01323':'manual','2603.18656':'auto'}
    for pid, origin in expected_origins.items():
        require(pubs[pid]['label_source']==origin,
                f'Frozen holdout {pid} has incompatible label source')
    counts=Counter();pubcounts=Counter()
    for row in pubs.values():
        counts[row['partition']]+=int(row['labeled_queries'])
        pubcounts[row['partition']]+=1
    require(pubcounts['test']==2 and pubcounts['valid']==2 and pubcounts['train']>0,
            'Expected exactly 2 publication-level Test and 2 Valid holdouts')
    codep=(repo/'scripts/m3_global5/M3_GLOBAL5_PREPARE_READONLY.py').read_text(encoding='utf-8')
    codet=(repo/'scripts/m3_global5/M3_GLOBAL5_TRAIN_VALIDATE.py').read_text(encoding='utf-8')
    patched_p=patch_prepare(codep)
    patched_t=patch_trainer(codet)
    # Ensure all validations finish BEFORE writing any file.
    csv_path=outputs[0]
    config.mkdir(parents=True,exist_ok=True)
    with csv_path.open('x',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=COLS)
        writer.writeheader();writer.writerows(sorted(pubs.values(),key=lambda x:(x['range'],x['arxiv_id'])))
    print('[WROTE]',csv_path,flush=True)
    warn_new=sum(x['label_source']=='unverified' for x in pubs.values())
    man={
        'status':'PASS','protocol_id':PROTOCOL,'scope':'5 Range latest Drive snapshots 2026-11-29',
        'seed':'same four frozen holdout IDs retained from V1; no fresh random selection',
        'publication_count':len(pubs),'global_query_counts':dict(counts),
        'global_publication_counts':dict(pubcounts),'sources':source_meta,
        'all_source_pairs':sum(x['pairs'] for x in source_meta.values()),
        'all_source_queries':sum(x['queries'] for x in source_meta.values()),
        'global_holdouts':HOLDOUTS,
        'holdout_provenance':'V1 pre-Test split (not selected from V2 performance)',
        'previous_frozen_split_csv_sha256':prior['split_csv_sha256'],
        'split_csv_sha256':sha(csv_path),
        'source_label_unverified_new_publications':warn_new,
        'caveats':['New Drive data are NOT byte-identical to previous Global5 source.',
                   'Test publications were already evaluated in historical experiment. New Test must not be used to select features/models.',
                   'Manual/auto provenance for newly added Train publications is unverified unless crosschecked against data-owner labels.',
                   'Unknown queries are already excluded in provided candidate pair source; do not relabel them.'],
    }
    write_new(outputs[1],json.dumps(man,ensure_ascii=False,indent=2)+'\n')
    write_new(outputs[2],patched_p)
    write_new(outputs[3],patched_t)
    print('[PASS] Source data frozen, 5 ranges unified. New source counts:',dict(counts),flush=True)
    print('[PASS] Frozen Test and Valid IDs preserved exactly, LR13 primary remains unchanged',flush=True)
    print(f'[NOTE] {warn_new} publications not in original label-origin map are Train-only: provenance should be confirmed with data owner',flush=True)
    print('[NEXT] Prepare using scripts/m3_global5_v2/M3_GLOBAL5_PREPARE_V2.py with V2 manifest, then train V2 and export.',flush=True)

if __name__=='__main__':
    main()
