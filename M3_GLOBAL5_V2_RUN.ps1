# Global5 V2: NEW Drive dataset, preserving original M3-model experiment.
# Each phase fails fast and uses NEW output folders. Never overwrites V1.
# Run from repo root with .venv activated:
#   .\M3_GLOBAL5_V2_RUN.ps1 -Phase freeze
#   .\M3_GLOBAL5_V2_RUN.ps1 -Phase prepare
#   .\M3_GLOBAL5_V2_RUN.ps1 -Phase train
#   .\M3_GLOBAL5_V2_RUN.ps1 -Phase test
#   .\M3_GLOBAL5_V2_RUN.ps1 -Phase export
#   .\M3_GLOBAL5_V2_RUN.ps1 -Phase audit
param(
    [ValidateSet('freeze','prepare','train','test','export','audit','all')]
    [string]$Phase = 'freeze',
    [int]$NumThreads = 4
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($NumThreads -lt 1 -or $NumThreads -gt 32) { throw 'NumThreads must be 1..32' }
if (-not (Test-Path '.\scripts\m3_global5\M3_GLOBAL5_TEST_AND_EXPORT.py')) {
    throw 'Run from repository root of arXir_project_ML (M3-model branch)'
}
$cfg = '.\configs\m3_global5_v2'
$prep = '.\outputs\global5_prepared_v2_01'
$models = '.\outputs\global5_models_v2_01'
$test = '.\outputs\global5_test_v2_01'
$pred = '.\outputs\global5_predictions_v2_01'
$split = "$cfg\global5_publication_split_v2.csv"
$manifest = "$cfg\global5_split_manifest_v2.json"
$src = '.\data\m3\global5_input_v2'
function Invoke-Python([string[]]$Arguments) {
    Write-Host ('[RUN] python ' + ($Arguments -join ' ')) -ForegroundColor Cyan
    & python @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Python failed with exit code $LASTEXITCODE" }
}
function Freeze-Global5 {
    Invoke-Python @('.\M3_GLOBAL5_V2_FREEZE_INPUTS_AND_PATCH.py','--repo','.')
}
function Prepare-Global5 {
    Invoke-Python @('.\scripts\m3_global5_v2\M3_GLOBAL5_PREPARE_V2.py',
        '--split',$split,'--manifest',$manifest,
        '--r1',"$src\range_1\dataset_pairs.parquet",
        '--r2',"$src\range_2\dataset_pairs.parquet",
        '--r3',"$src\range_3\dataset_pairs.parquet",
        '--r4',"$src\range_4\dataset_pairs.parquet",
        '--r5',"$src\range_5\dataset_pairs.parquet",
        '--out-dir',$prep)
}
function Train-Global5 {
    Invoke-Python @('.\scripts\m3_global5_v2\M3_GLOBAL5_TRAIN_VALIDATE_V2.py',
        '--prepared-dir',$prep,'--out-dir',$models,'--num-threads',"$NumThreads")
}
function Test-Global5 {
    Invoke-Python @('-m','scripts.m3_global5.M3_GLOBAL5_TEST_AND_EXPORT',
        '--phase','test','--prepared-dir',$prep,'--model-dir',$models,
        '--split',$split,'--manifest',$manifest,'--out-dir',$test)
}
function Export-Global5 {
    Invoke-Python @('-m','scripts.m3_global5.M3_GLOBAL5_TEST_AND_EXPORT',
        '--phase','export','--prepared-dir',$prep,'--model-dir',$models,
        '--split',$split,'--manifest',$manifest,'--out-dir',$pred)
}
function Audit-Global5 {
    Invoke-Python @('.\M3_GLOBAL5_V2_HANDOFF_AUDIT.py',
        '--repo','.','--prepared-dir',$prep,'--model-dir',$models,
        '--test-dir',$test,'--pred-dir',$pred,
        '--report-dir','.\outputs\global5_handoff_audit_v2_01')
}
switch ($Phase) {
    'freeze' { Freeze-Global5 }
    'prepare' { Prepare-Global5 }
    'train' { Train-Global5 }
    'test' { Test-Global5 }
    'export' { Export-Global5 }
    'audit' { Audit-Global5 }
    'all' {
        Freeze-Global5
        Prepare-Global5
        Train-Global5
        Test-Global5
        Export-Global5
        Audit-Global5
    }
}
Write-Host "[DONE] Phase $Phase completed" -ForegroundColor Green
