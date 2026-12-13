#!/usr/bin/env bash
set -euo pipefail
# Run on Node B from the llm-stack repo root.
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e '.[ui]'
echo "Installed. Next: scripts/download_models.sh, then start xnch-llmd."
