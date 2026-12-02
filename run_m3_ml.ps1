# Milestone 3 - Reference Matching: Machine Learning & Evaluation.
# Default is a read-only source check; every producing phase refuses overwrite.
param(
    [ValidateSet('check','prepare','train','test','export','audit','all')]
    [string]$Phase = 'check',
    [ValidateRange(1,32)][int]$NumThreads = 4,
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]*$')][string]$RunId = 'final',
    [string]$InputDir = '.\data\m3\inputs',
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
$cfg = '.\configs\m3_ml'
$runRoot = ".\outputs\m3_ml\$RunId"
$prep = "$runRoot\prepared"
$models = "$runRoot\models"
$test = "$runRoot\test"
$pred = "$runRoot\predictions"
$audit = if ($AuditReportDir) { $AuditReportDir } else { "$runRoot\audit" }
$split = "$cfg\publication_split.csv"
$manifest = "$cfg\split_manifest.json"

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
        throw 'Frozen split/manifest missing. Restore configuration; do not select a new split.'
    }
}
function Prepare-M3([switch]$CheckOnly) {
    $arguments = @('-m','src.m3_matching.ml.prepare',
        '--split',$split,'--manifest',$manifest,
        '--r1',"$InputDir\range_1\dataset_pairs.parquet",
        '--r2',"$InputDir\range_2\dataset_pairs.parquet",
        '--r3',"$InputDir\range_3\dataset_pairs.parquet",
        '--r4',"$InputDir\range_4\dataset_pairs.parquet",
        '--r5',"$InputDir\range_5\dataset_pairs.parquet",'--out-dir',$prep)
    if ($CheckOnly) { $arguments += '--check-only' }
    Invoke-Python -Arguments $arguments
}
function Train-M3 {
    Invoke-Python -Arguments @('-m','src.m3_matching.ml.train_validate',
        '--prepared-dir',$prep,'--out-dir',$models,'--num-threads',"$NumThreads")
}
function Test-M3 {
    Invoke-Python -Arguments @('-m','src.m3_matching.ml.evaluate_export',
        '--phase','test','--prepared-dir',$prep,'--model-dir',$models,
        '--split',$split,'--manifest',$manifest,'--out-dir',$test)
}
function Export-M3 {
    Invoke-Python -Arguments @('-m','src.m3_matching.ml.evaluate_export',
        '--phase','export','--prepared-dir',$prep,'--model-dir',$models,
        '--split',$split,'--manifest',$manifest,'--out-dir',$pred)
}
function Audit-M3 {
    Invoke-Python -Arguments @('-m','src.m3_matching.ml.audit',
        '--repo','.','--prepared-dir',$prep,'--model-dir',$models,
        '--test-dir',$test,'--pred-dir',$pred,'--report-dir',$audit,
        '--split',$split,'--manifest',$manifest,'--source-dir',$InputDir)
}
Push-Location $PSScriptRoot
try {
    Assert-FrozenConfig
    switch ($Phase) {
        'check' { Prepare-M3 -CheckOnly }
        'prepare' { Assert-NewOutput $prep; Prepare-M3 }
        'train' { Assert-NewOutput $models; Train-M3 }
        'test' { Assert-NewOutput $test; Test-M3 }
        'export' { Assert-NewOutput $pred; Export-M3 }
        'audit' { Assert-NewOutput $audit; Audit-M3 }
        'all' {
            foreach ($path in @($prep,$models,$test,$pred,$audit)) { Assert-NewOutput $path }
            Prepare-M3
            Train-M3
            Test-M3
            Export-M3
            Audit-M3
        }
    }
    Write-Host "[DONE] Phase $Phase completed" -ForegroundColor Green
}
finally { Pop-Location }
