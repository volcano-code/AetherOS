#!/usr/bin/env bash
# Standard library only. Recount receipts, inspect the release and test its offline replay.
set -euo pipefail
cd "$(dirname "$0")/../.."
export GIT_ALLOW_PROTOCOL=file GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0
export PYTHONDONTWRITEBYTECODE=1 PIP_NO_INDEX=1 HF_HUB_OFFLINE=1
unset PYTHONPATH PYTHONHOME
bash scripts/verify_upstream_pin.sh
python -ISB scripts/aetheros_closeout.py --published
python -BS -m unittest discover -s tests -p 'test_2[2-6]*.py'
python -ISB scripts/aetheros_atomic_score.py verify
python -ISB scripts/aetheros_atomic_score.py verify --focus
(cd docs/evidence/r5-02 && sha256sum -c SHA256SUMS)
python -ISB scripts/aetheros_reliable.py verify --scope blind
python -ISB scripts/aetheros_reliable_dev.py verify
python -ISB scripts/aetheros_reliable_native.py verify
python -ISB scripts/aetheros_confirmation.py verify
python -ISB scripts/aetheros_reliable_diagnostics.py verify
python -ISB scripts/aetheros_reliable_smoke.py
python -ISB scripts/aetheros_reliable_report.py --check
python -ISB docs/evidence/r5-02/recount.py
python -BS -m unittest discover -s tests -p 'test_r5*.py'
temp=$(mktemp -d)
trap 'rm -rf -- "$temp"' EXIT
(
  cd releases/candidates
  zip=AetherOS-R4.26.0-rc1.zip
  sha256sum -c "$zip.sha256"
  python -ISB -m zipfile -e "$zip" "$temp"
)
cd "$temp"
python -ISB replay.py
