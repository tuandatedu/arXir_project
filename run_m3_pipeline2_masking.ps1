param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('check', 'prepare', 'train', 'test', 'export', 'audit', 'all')]
    [string]$Phase,
    [string]$InputDir,
    [string]$MetadataDir,
    [string]$BaselineRun,
    [string]$Policy,
    [string]$Report,
    [string]$RunDir,
    [switch]$Fixture,
    [string]$PythonExe = (Join-Path $PSScriptRoot '.venv\Scripts\python.exe')
)

$ErrorActionPreference = 'Stop'
$command = @('-B', '-m', 'src.m3_matching.ml_masking', '--phase', $Phase)
if ($InputDir) { $command += @('--input-dir', $InputDir) }
if ($MetadataDir) { $command += @('--metadata-dir', $MetadataDir) }
if ($BaselineRun) { $command += @('--baseline-run', $BaselineRun) }
if ($Policy) { $command += @('--policy', $Policy) }
if ($Report) { $command += @('--report', $Report) }
if ($RunDir) { $command += @('--run-dir', $RunDir) }
if ($Fixture) { $command += '--fixture' }
Push-Location -LiteralPath $PSScriptRoot
try {
    & $PythonExe @command
    $result = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $result
