param(
    [ValidateSet('api', 'fixture', 'live', 'tests')]
    [string]$Mode = 'api',
    [string]$Question = ''
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$testPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $testPython)) {
    $testPython = 'D:\Trang\TilLegal (Legal AI)\tillegal-ai-evidence-guards\.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $testPython)) {
    throw 'Run uv sync --all-groups in this folder first.'
}
# Keep test startup from applying migrations or consuming crawl jobs.
$env:SUPABASE_AUTO_MIGRATE = 'false'
$env:VBPL_API_WORKER_ENABLED = 'false'
switch ($Mode) {
    'api' { & $testPython -m src.main }
    'fixture' { & $testPython scripts/run_multiround.py }
    'live' {
        if ([string]::IsNullOrWhiteSpace($Question)) { throw 'Supply -Question for live mode.' }
        & $testPython scripts/run_multiround.py --allow-live --full-profile --question $Question
    }
    'tests' { & $testPython -m pytest tests/unit tests/graph tests/integration -q }
}
exit $LASTEXITCODE
