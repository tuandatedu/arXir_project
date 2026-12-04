param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('check', 'prepare', 'train', 'test', 'export', 'audit', 'all')]
    [string]$Phase,
    [string]$InputDir,
    [string]$SourceAudit,
    [string]$RunDir,
    [string[]]$HistoryLedger = @(),
    [ValidateRange(1, 256)]
    [int]$NumThreads = 4,
    [string]$PythonExe = (Join-Path $PSScriptRoot '.venv\Scripts\python.exe')
)

$ErrorActionPreference = 'Stop'
$arguments = @('-B', '-m', 'src.m3_matching.ml_original', '--phase', $Phase, '--num-threads', $NumThreads)
if ($InputDir) { $arguments += @('--input-dir', $InputDir) }
if ($SourceAudit) { $arguments += @('--source-audit', $SourceAudit) }
if ($RunDir) { $arguments += @('--run-dir', $RunDir) }
foreach ($ledger in $HistoryLedger) { $arguments += @('--history-ledger', $ledger) }
Push-Location -LiteralPath $PSScriptRoot
try {
    & $PythonExe @arguments
    $result = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $result
