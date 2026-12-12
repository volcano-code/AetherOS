#!/usr/bin/env bash
# Only a clean Git archive, reviewed bridge, uv's managed CPython and
# hash-checked wheels enter the build context. No host profile or .git.
set -euo pipefail
cd "$(dirname "$0")/../.."
out="${1:?supply an output file for the local image ID}"
bash scripts/verify_upstream_pin.sh
pin=$(git rev-parse HEAD:vendor/hermes)
[[ $(git -C vendor/hermes rev-parse HEAD) == "$pin" ]]
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
context="$stage/context"
mkdir -p "$context/hermes" "$context/bridge"
git -C vendor/hermes archive "$pin" | tar -x -C "$context/hermes"
test ! -e "$context/hermes/.env"
cp aetheros/integrations/hermes/{worker,proposal_bridge}.py "$context/bridge"
lock=$(sha256sum "$context/hermes/uv.lock" | cut -d' ' -f1)
bridge=$(cat "$context/bridge/"{worker,proposal_bridge}.py | sha256sum | cut -d' ' -f1)
uv python install --no-bin --install-dir "${UV_PYTHON_INSTALL_DIR:-$stage/python}" 3.14.9
cp -a "${UV_PYTHON_INSTALL_DIR:-$stage/python}/cpython-3.14.9-linux-x86_64-gnu" "$context/python"
uv export --project "$context/hermes" --no-dev --no-default-groups --frozen \
  --no-emit-project --no-header >"$stage/requirements.txt"
(cd "$context/hermes" && uv pip install --python "$context/python/bin/python" --target "$context/deps" \
  --require-hashes --only-binary :all: -r "$stage/requirements.txt")
cp scripts/ci/model-runtime.Dockerfile "$context/Dockerfile"
docker build --network=none --pull=false --iidfile "$stage/image.id" \
  --label "io.aetheros.hermes=$pin" --label "io.aetheros.lock=$lock" \
  --label "io.aetheros.bridge=$bridge" "$context"
mkdir -p "$(dirname "$out")"
cp "$stage/image.id" "$out"
