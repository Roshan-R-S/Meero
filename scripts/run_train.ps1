Param(
    [switch]$InstallRequirements
)

$python = Join-Path $PSScriptRoot '..\build\ci312-full\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) {
    throw "Set up the Python 3.12 environment described in README.md first."
}

if ($InstallRequirements) {
    Write-Host "Installing pinned requirements..."
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}

# Reproducible environment variables
$env:PYTHONHASHSEED = "42"
$env:TF_DETERMINISTIC_OPS = "1"
$env:TF_ENABLE_ONEDNN_OPTS = "0"
$env:OMP_NUM_THREADS = "1"

Write-Host "Starting deterministic training..."
& $python scripts/train_and_package.py --epochs 100 --batch 8 --out-dir models 2>&1 | Tee-Object -FilePath training.log

if ($LASTEXITCODE) { exit $LASTEXITCODE }
Write-Host "Training complete. Logs: training.log"
