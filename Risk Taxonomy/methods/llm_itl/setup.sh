#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3.9 -m venv .venv
if [[ ! -d official_repo ]]; then
  git clone --depth 1 https://github.com/Xiaohao-Yang/LLM-ITL.git official_repo
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install -r official_repo/requirements.txt
echo "LLM-ITL adapter and official research code are ready."
