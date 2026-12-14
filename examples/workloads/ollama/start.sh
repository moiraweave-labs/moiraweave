#!/usr/bin/env bash
# Run from a running Linux MoiraWeave Compose workspace.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
test -f moiraweave.yaml && test -d .moiraweave/workloads || { echo "Run moira up first in this directory." >&2; exit 1; }
export MODEL="${MODEL:-gemma4:12b}"
export BIND="$(docker network inspect moiraweave-net --format '{{(index .IPAM.Config 0).Gateway}}')"
client_ip() {
  docker inspect "$(docker compose ps -q "$1")" --format '{{(index .NetworkSettings.Networks "moiraweave-net").IPAddress}}'
}
worker=$(client_ip worker)
gateway=$(client_ip api-gateway)
export ALLOWED_CLIENTS="$worker,$gateway,$BIND"
target=.moiraweave/workloads/local-assistant
mkdir -p "$target"
if [[ -f "$target/workload.yaml" ]] && ! cmp -s <(sed "s/host.docker.internal/$BIND/" "$src/workload.yaml") "$target/workload.yaml"; then
  echo "Existing manifest differs. Review $target/workload.yaml before replacing it." >&2
  exit 1
fi
sed "s/host.docker.internal/$BIND/" "$src/workload.yaml" > "$target/workload.yaml"
exec python3 "$src/agent.py"
