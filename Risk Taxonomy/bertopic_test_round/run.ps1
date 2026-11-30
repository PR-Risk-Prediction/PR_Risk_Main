$ErrorActionPreference = "Stop"
$testRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonPath = Join-Path $testRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw "Local virtual environment is missing. Create .venv and install requirements.txt first."
}

& $pythonPath (Join-Path $testRoot "run_bertopic_test.py")

