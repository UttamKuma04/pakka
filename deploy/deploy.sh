#!/usr/bin/env bash
# Send the code and the keys to the server, build there, and wait until it answers over HTTPS.
#   deploy/deploy.sh <server-ip>
set -euo pipefail
cd "$(dirname "$0")/.."
IP="${1:?usage: deploy/deploy.sh <server-ip>}"
KEY="${PAKKA_SSH_KEY:-$HOME/.ssh/pakka-deploy}"
SITE_HOST="${IP//./-}.sslip.io"
SSH=(ssh -i "$KEY" -o StrictHostKeyChecking=accept-new "ubuntu@$IP")

"${SSH[@]}" 'mkdir -p pakka/app && install -d -m 700 pakka/secrets'
rsync -az --delete --exclude __pycache__ --exclude .DS_Store --exclude '.env*' --exclude /deploy/cloudflare --exclude .venv \
  -e "ssh -i $KEY" --relative \
  src db data queries web deploy voice pyproject.toml uv.lock .dockerignore "ubuntu@$IP:pakka/app/"

# Only the keys each part needs leave this computer, through ssh and never on a command line.
grep -E '^(ANTHROPIC_API_KEY|SARVAM_API_KEY|TYPESAFE_API_KEY|LIVEKIT_[A-Z_]+|LANGSMITH_[A-Z_]+)=' .env |
  "${SSH[@]}" 'umask 077; cat > pakka/secrets/keys.env'
grep -E '^(DEEPGRAM_API_KEY|CARTESIA_API_KEY|LIVEKIT_[A-Z_]+)=' .env |
  "${SSH[@]}" 'umask 077; cat > pakka/secrets/voice.env'

"${SSH[@]}" "SITE_HOST=$SITE_HOST bash -s" <<'REMOTE'
set -euo pipefail
export SITE_HOST KEYS_FILE=~/pakka/secrets/keys.env VOICE_KEYS_FILE=~/pakka/secrets/voice.env
own=~/pakka/secrets/server.env # made once on the server: the database keeps its first password
if [ ! -f "$own" ]; then
  umask 077
  printf 'API_KEY=%s\nPOSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 24)" > "$own"
fi
cd ~/pakka/app
docker compose --env-file "$own" -f deploy/compose.prod.yml up -d --build --remove-orphans
docker compose -p pakka restart caddy # a changed Caddyfile is only read at the start
docker image prune -f >/dev/null
REMOTE

echo "Waiting for https://$SITE_HOST/health"
for _ in $(seq 40); do
  curl -fsS --max-time 5 "https://$SITE_HOST/health" 2>/dev/null && { echo; echo "Live: https://$SITE_HOST"; exit 0; }
  sleep 5
done
echo "No answer. Look at the logs: ssh -i $KEY ubuntu@$IP docker compose -p pakka logs --tail 50" >&2
exit 1
