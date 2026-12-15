#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON_BIN:-python3.9}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python executable '$PYTHON_BIN' was not found. Install Python 3.9 or run PYTHON_BIN=python3.x bash setup.sh." >&2
  exit 1
fi
if [[ ! -x .venv/bin/python ]]; then
  "$PYTHON_BIN" -m venv .venv
fi
if [[ ! -d official_repo ]]; then
  git clone --depth 1 https://github.com/Xiaohao-Yang/LLM-ITL.git official_repo
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r official_repo/requirements.txt
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -c "import accelerate, bitsandbytes, huggingface_hub, torch, transformers; print('PyTorch:', torch.__version__); print('CUDA:', torch.cuda.is_available()); print('Transformers:', transformers.__version__); print('bitsandbytes:', bitsandbytes.__version__)"
echo "LLM-ITL adapter, 4-bit support and official research code are ready."
