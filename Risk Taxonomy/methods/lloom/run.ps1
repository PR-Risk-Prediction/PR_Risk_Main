$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    throw "Run .\setup.ps1 first."
}

# text_lloom reads a bundled UTF-8 JavaScript asset without specifying its
# encoding. Force UTF-8 mode so that import works on Windows code pages.
$env:PYTHONUTF8 = "1"
& .\.venv\Scripts\python.exe .\run.py @args
