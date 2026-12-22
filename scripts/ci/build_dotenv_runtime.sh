#!/usr/bin/env bash
# Add only the upstream console entry point to the local pytest image.
# dotenv and its Click dependency are supplied by the pinned read-only snapshot.
set -euo pipefail
base="${1:?local pytest image ID}"
out="${2:?new image ID path}"
[[ $base =~ ^sha256:[0-9a-f]{64}$ && ! -e $out ]]
[[ "$(docker image inspect --format '{{.Id}}' "$base")" = "$base" ]]
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cat > "$stage/dotenv" <<'ENTRY'
#!/usr/local/bin/python
from dotenv.__main__ import cli
cli()
ENTRY
chmod 755 "$stage/dotenv"
touch -d '@0' "$stage/dotenv"
printf 'FROM %s\nCOPY dotenv /usr/local/bin/dotenv\n' "$base" > "$stage/Dockerfile"
docker build --network=none --pull=false --iidfile "$stage/id" "$stage"
cp "$stage/id" "$out"
