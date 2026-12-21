#!/usr/bin/env bash
# Reuse a locally built AetherOS test image and cached wheels. No pulls or installs on the host.
set -euo pipefail
base="${1:?local test image ID}"
out="${2:?new output image ID path}"
[[ $base =~ ^sha256:[0-9a-f]{64}$ && ! -e $out ]]
[[ "$(docker image inspect --format '{{.Id}}' "$base")" == "$base" ]]
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
uv pip install --offline --only-binary :all: --python "${PYTHON:-python3.12}" \
    --target "$stage/deps" pytest==9.2.0 iniconfig==2.3.1 packaging==26.4 \
    pluggy==1.7.0 pygments==2.21.0
printf 'FROM %s\nCOPY deps /opt/testdeps\n' "$base" > "$stage/Dockerfile"
docker build --network=none --pull=false --iidfile "$stage/image.id" "$stage"
cp "$stage/image.id" "$out"
