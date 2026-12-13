$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $venvPython)) {
    if (Test-Path -LiteralPath ".venv") {
        throw "The .venv folder is incomplete. Delete only '$PSScriptRoot\.venv', then rerun setup.ps1."
    }

    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    $python311 = Get-Command python3.11 -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        & $pyLauncher.Source -3.11 -c "import sys; assert sys.version_info[:2] == (3, 11)"
        if ($LASTEXITCODE -ne 0) {
            throw "Python 3.11 is not installed. Run 'py install 3.11', close and reopen PowerShell, then rerun setup.ps1."
        }
        & $pyLauncher.Source -3.11 -m venv .venv
    } elseif ($python311) {
        & $python311.Source -c "import sys; assert sys.version_info[:2] == (3, 11)"
        if ($LASTEXITCODE -ne 0) {
            throw "The python3.11 command is present but unusable. Install Python 3.11, close and reopen PowerShell, then rerun setup.ps1."
        }
        & $python311.Source -m venv .venv
    } else {
        throw "Python 3.11 is required. Install it with 'py install 3.11' or from python.org, close and reopen PowerShell, then rerun setup.ps1."
    }

    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        throw "Python 3.11 was found, but creation of .venv failed. Review the error above and rerun setup.ps1."
    }
}

& $venvPython -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }

& $venvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "LLooM dependency installation failed." }

& $venvPython -c "import nltk; nltk.download('punkt_tab', quiet=False, raise_on_error=True)"
if ($LASTEXITCODE -ne 0) { throw "Downloading the NLTK punkt_tab resource failed." }

Write-Host "LLooM environment is ready."
