# Default: read-only source checks. `all` never re-runs `freeze`.
param(
    [ValidateSet('check','freeze','prepare','train','test','export','audit','all')]
    [string]$Phase = 'check',
    [ValidateRange(1,32)][int]$NumThreads = 4,
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]*$')][string]$RunId = 'v2_01',
    [string]$PythonExe = '',
    [string]$AuditReportDir = '',
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $PythonExe) {
    $localPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    $PythonExe = if (Test-Path -LiteralPath $localPython) { $localPython } else { 'python' }
}
$cfg = '.\configs\m3_global5_v2'
$prep = ".\outputs\global5_prepared_$RunId"
$models = ".\outputs\global5_models_$RunId"
$test = ".\outputs\global5_test_$RunId"
$pred = ".\outputs\global5_predictions_$RunId"
$audit = if ($AuditReportDir) { $AuditReportDir } else { ".\outputs\global5_handoff_audit_$RunId" }
$split = "$cfg\global5_publication_split_v2.csv"
$manifest = "$cfg\global5_split_manifest_v2.json"
$src = '.\data\m3\global5_input_v2'

function Invoke-Python([string[]]$Arguments) {
    $command = @($PythonExe) + $Arguments
    if ($DryRun) {
        Write-Output ('[DRY-RUN] ' + (ConvertTo-Json -Compress -InputObject $command))
        return
    }
    Write-Host ('[RUN] ' + ($command -join ' ')) -ForegroundColor Cyan
    & $PythonExe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Python failed with exit code $LASTEXITCODE" }
}
function Assert-NewOutput([string]$Path) {
    if (-not $DryRun -and (Test-Path -LiteralPath $Path)) {
        throw "Refusing to overwrite existing output: $Path. Choose a NEW -RunId, or audit existing artifacts with a NEW -AuditReportDir."
    }
}
function Assert-FrozenConfig {
    if (-not $DryRun -and (-not (Test-Path -LiteralPath $split) -or -not (Test-Path -LiteralPath $manifest))) {
        throw 'Committed V2 split/manifest missing. Restore frozen configuration; do not select a new split.'
    }
}
function Prepare-Global5([switch]$CheckOnly) {
    $arguments = @('-m','scripts.m3_global5_v2.M3_GLOBAL5_PREPARE_V2',
        '--split',$split,'--manifest',$manifest,
        '--r1',"$src\range_1\dataset_pairs.parquet",
        '--r2',"$src\range_2\dataset_pairs.parquet",
        '--r3',"$src\range_3\dataset_pairs.parquet",
        '--r4',"$src\range_4\dataset_pairs.parquet",
        '--r5',"$src\range_5\dataset_pairs.parquet",'--out-dir',$prep)
    if ($CheckOnly) { $arguments += '--check-only' }
    Invoke-Python -Arguments $arguments
}
function Train-Global5 {
    Invoke-Python -Arguments @('-m','scripts.m3_global5_v2.M3_GLOBAL5_TRAIN_VALIDATE_V2',
        '--prepared-dir',$prep,'--out-dir',$models,'--num-threads',"$NumThreads")
}
function Test-Global5 {
    Invoke-Python -Arguments @('-m','scripts.m3_global5.M3_GLOBAL5_TEST_AND_EXPORT',
        '--phase','test','--prepared-dir',$prep,'--model-dir',$models,
        '--split',$split,'--manifest',$manifest,'--out-dir',$test)
}
function Export-Global5 {
    Invoke-Python -Arguments @('-m','scripts.m3_global5.M3_GLOBAL5_TEST_AND_EXPORT',
        '--phase','export','--prepared-dir',$prep,'--model-dir',$models,
        '--split',$split,'--manifest',$manifest,'--out-dir',$pred)
}
function Audit-Global5 {
    Invoke-Python -Arguments @('-m','scripts.m3_global5_v2.M3_GLOBAL5_HANDOFF_AUDIT_V2',
        '--repo','.','--prepared-dir',$prep,'--model-dir',$models,
        '--test-dir',$test,'--pred-dir',$pred,'--report-dir',$audit)
}
Push-Location $PSScriptRoot
try {
    if ($Phase -ne 'freeze') { Assert-FrozenConfig }
    switch ($Phase) {
        'check' { Prepare-Global5 -CheckOnly }
        'freeze' {
            # Historical generator; never part of normal V2 reproduction.
            foreach ($path in @($split,$manifest,
                '.\scripts\m3_global5_v2\M3_GLOBAL5_PREPARE_V2.py',
                '.\scripts\m3_global5_v2\M3_GLOBAL5_TRAIN_VALIDATE_V2.py')) { Assert-NewOutput $path }
            Invoke-Python -Arguments @('.\M3_GLOBAL5_V2_FREEZE_INPUTS_AND_PATCH.py','--repo','.')
        }
        'prepare' { Assert-NewOutput $prep; Prepare-Global5 }
        'train' { Assert-NewOutput $models; Train-Global5 }
        'test' { Assert-NewOutput $test; Test-Global5 }
        'export' { Assert-NewOutput $pred; Export-Global5 }
        'audit' { Assert-NewOutput $audit; Audit-Global5 }
        'all' {
            foreach ($path in @($prep,$models,$test,$pred,$audit)) { Assert-NewOutput $path }
            Prepare-Global5
            Train-Global5
            Test-Global5
            Export-Global5
            Audit-Global5
        }
    }
    Write-Host "[DONE] Phase $Phase completed" -ForegroundColor Green
}
finally { Pop-Location }
