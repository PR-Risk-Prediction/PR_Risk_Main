$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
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
& .\.venv\Scripts\python.exe -m pip install -r .\official_repo\requirements.txt
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -c "import accelerate, bitsandbytes, huggingface_hub, torch, transformers; print('PyTorch:', torch.__version__); print('CUDA:', torch.cuda.is_available()); print('Transformers:', transformers.__version__); print('bitsandbytes:', bitsandbytes.__version__)"
Write-Host "LLM-ITL adapter, 4-bit support and official research code are ready."
