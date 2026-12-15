$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath ".venv")) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        py -3.9 -m venv .venv
    } else {
        python -m venv .venv
    }
}

if (-not (Test-Path -LiteralPath "official_repo")) {
    git clone --depth 1 https://github.com/Xiaohao-Yang/LLM-ITL.git official_repo
}

& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m pip install -r .\official_repo\requirements.txt
Write-Host "LLM-ITL adapter and official research code are ready."
