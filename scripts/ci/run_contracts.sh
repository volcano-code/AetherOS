#!/usr/bin/env bash
set -euo pipefail

python -m compileall -q aetheros scripts
python -m unittest discover -s tests -v
