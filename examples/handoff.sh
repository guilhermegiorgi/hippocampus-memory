#!/usr/bin/env bash
set -euo pipefail

repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
image=hippocampus-memory-example
data_dir=$(mktemp -d)
container=
cleanup() {
    if [[ -n "$container" ]]; then
        docker rm -f "$container" >/dev/null || true
    fi
    rm -rf -- "$data_dir"
}
trap cleanup EXIT

echo "Building the Hippocampus example image..."
docker build -f "$repo_dir/server/Dockerfile" -t "$image" "$repo_dir"
cp -R "$repo_dir/examples/base" "$data_dir/base"
cp "$repo_dir/AGENTS.md" "$data_dir/base/AGENTS.md"
git -C "$data_dir/base" init -q -b main
git -C "$data_dir/base" add .
git -C "$data_dir/base" -c user.name=example-seed -c user.email=example-seed@example.invalid \
    -c commit.gpgsign=false commit -qm 'Seed the fictional example'

# Keep both generated bearer tokens in the temporary directory.
(
    umask 077
    docker run --rm "$image" python -c '
import json
from hippocampus_memory.domain.identity import new_token

print(json.dumps([
    {"agent": "ops-agent", "role": "owner", "token": new_token()},
    {"agent": "qa-agent", "role": "collaborator", "token": new_token()},
]))
' > "$data_dir/agents.yml"
)

container=$(docker run -d --user "$(id -u):$(id -g)" \
    --mount "type=bind,source=$data_dir,target=/data" "$image")
if ! docker exec -i "$container" python - < "$repo_dir/examples/handoff.py"; then
    docker logs "$container" >&2
    exit 1
fi
git -C "$data_dir/base" log -2 --format='%h %an %s'
