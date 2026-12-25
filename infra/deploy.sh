#!/bin/bash
# Put one commit on the server: infra/deploy.sh [COMMIT]     (default: the last one)
#
# To go back, run it with an older commit. Its image is still on the server, so nothing
# is built again. A few seconds of downtime are expected; no refund or message is lost.
set -euo pipefail
cd "$(dirname "$0")/.."

TAG=$(git rev-parse --short=12 "${1:-HEAD}^{commit}")
IMAGE=support-agent:$TAG
SERVER=${SERVER:-ubuntu@$(terraform -chdir=infra output -raw address)}
SSH=(ssh -i "${SSH_KEY:-$HOME/.ssh/support-agent}" -o StrictHostKeyChecking="${STRICT_HOST_KEY:-accept-new}")

# From the commit, not from the folder: a change that is not committed, or a secret that
# lies around, cannot reach the server
if ! "${SSH[@]}" "$SERVER" docker image inspect "$IMAGE" >/dev/null 2>&1; then
  git archive "$TAG" | docker buildx build --platform linux/amd64 --tag "$IMAGE" --load -
  docker save "$IMAGE" | gzip | "${SSH[@]}" "$SERVER" docker load
fi
git archive "$TAG" compose.yaml provider infra/Caddyfile data-pack/mock_payments.py |
  "${SSH[@]}" "$SERVER" 'mkdir -p support-agent && tar -x -C support-agent'

"${SSH[@]}" "$SERVER" bash -s "$TAG" <<'ON_THE_SERVER'
set -euo pipefail
cd support-agent

# Made once. The two random values never leave the server
if [ ! -f .env ]; then
  (umask 077 && cat > .env) <<SETTINGS
DOMAIN=support-agent.amsakib.com
# Let's Encrypt's test service. Delete this line for a real certificate
ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory
POSTGRES_PASSWORD=$(openssl rand -hex 32)
SESSION_SECRET=$(openssl rand -hex 32)
# Scripted answers. Delete this line after entering the key below
FAKE_MODEL=1
# The test chat and the demo reset. Delete this line for real use
DEMO_MODE=1
OPENROUTER_API_KEY=
APP_VERSION=
SETTINGS
fi
sed -i "s/^APP_VERSION=.*/APP_VERSION=$1/" .env

docker network inspect support-agent >/dev/null 2>&1 || docker network create support-agent
# Never replaced: the provider's records exist only in its memory
docker compose --file provider/compose.yaml up --detach --wait --no-recreate

docker compose up --detach --wait postgres
# The old version still runs. Migrations only add things, so it is not disturbed
docker compose run --rm --no-TTY api python -m support_agent.bootstrap </dev/null
docker compose --profile server up --detach --wait --no-build
docker compose restart caddy # reads its Caddyfile again

curl --silent --show-error --fail http://127.0.0.1:8000/health
echo
ON_THE_SERVER
