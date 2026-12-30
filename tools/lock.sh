#!/usr/bin/env bash
# Write the exact package versions to requirements.txt and requirements-dev.txt.
# Existing versions are kept where possible; add --upgrade to get the newest ones.
# Needs uv: pip install uv
set -euo pipefail
cd "$(dirname "$0")/.."
for name in requirements requirements-dev; do
  uv pip compile --quiet --universal --python-version 3.11 --generate-hashes "$@" -o "$name.txt" "$name.in"
done
