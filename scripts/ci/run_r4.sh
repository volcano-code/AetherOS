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
(cd docs/evidence/r5-03 && sha256sum -c SHA256SUMS)
python -ISB scripts/aetheros_causal.py verify
python -ISB docs/evidence/r5-03/recount.py
python -ISB scripts/aetheros_causal_retry.py verify
python -ISB scripts/aetheros_causal_holdout.py verify
python -ISB scripts/aetheros_causal_subtests.py
python -ISB docs/evidence/r5-03/retry/recount_retry.py
python -ISB scripts/aetheros_causal_alignment.py --check
python -ISB scripts/aetheros_causal_report.py --check
python -ISB scripts/aetheros_causal_smoke.py
python -ISB scripts/aetheros_causal_search.py verify
python -ISB scripts/aetheros_causal_transfer.py verify
python -ISB scripts/aetheros_causal_refine.py verify
python -ISB scripts/aetheros_causal_integrate.py
python -ISB scripts/aetheros_causal_direct.py check
python -ISB scripts/aetheros_causal_direct_score.py verify
python -ISB scripts/aetheros_causal_tag_tests.py
python -ISB scripts/aetheros_causal_tickets.py --check
python -ISB docs/evidence/r5-03/direct/recount_direct.py
python -ISB scripts/aetheros_causal_delivery.py
python -ISB scripts/aetheros_causal_diagnostics.py
python -ISB scripts/aetheros_causal_regressions.py
python -ISB scripts/aetheros_causal_example.py
python -ISB scripts/aetheros_causal_example.py --mode adaptive
python -ISB scripts/aetheros_causal_package.py
python -ISB scripts/aetheros_causal_iterator.py
python -ISB scripts/aetheros_causal_exhibits.py
python -ISB scripts/aetheros_causal_sequence.py
python -ISB scripts/aetheros_causal_followup.py
python -ISB scripts/aetheros_causal_compat.py
python -ISB scripts/aetheros_causal_link.py
python -ISB scripts/aetheros_causal_siblings.py
python -ISB scripts/aetheros_semantic_score.py verify
python -ISB scripts/aetheros_semantic_score.py verify --choice
python -ISB scripts/aetheros_semantic_compare.py
python -ISB scripts/aetheros_intervention_score.py verify
python -ISB scripts/aetheros_contrast_score.py verify
python -ISB scripts/aetheros_portfolio_score.py verify
python -ISB scripts/aetheros_portfolio_followup.py verify
python -ISB scripts/aetheros_portfolio_report.py --check
(cd docs/evidence/r5-09 && sha256sum -c SHA256SUMS)
python -ISB scripts/aetheros_response_score.py verify
python -ISB scripts/aetheros_response_intake.py
python -ISB scripts/aetheros_response_report.py --check
python -ISB scripts/aetheros_response_recovery.py verify
python -ISB scripts/aetheros_response_compat.py
(cd docs/evidence/r5-10 && sha256sum -c SHA256SUMS)
python -ISB scripts/aetheros_contrast_native.py
python -ISB scripts/aetheros_contrast_report.py --check
(cd docs/evidence/r5-08 && sha256sum -c SHA256SUMS)
(cd docs/evidence/r5-07 && sha256sum -c SHA256SUMS)
(cd docs/evidence/r5-06 && sha256sum -c SHA256SUMS)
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
