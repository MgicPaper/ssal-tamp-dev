#!/usr/bin/env bash
# Start the stack in tunnel mode (Cloudflare quick tunnel): public https URL, APP_ENV=prod.
# Same steps as deploy/tunnel-up.ps1:
#   1. ensure deploy/was.env has SESSION_SECRET (generated from /dev/urandom if missing,
#      only that line is written, never printed) and the Kakao keys prod requires;
#   2. start cloudflared first, read its https://*.trycloudflare.com URL from the logs,
#      write DEV_TUNNEL_URL=<url> into deploy/.env (only that line);
#   3. bring up the rest of the stack; print the Kakao Redirect URI / webhook URL and the
#      stop command.
#
#   deploy/tunnel-up.sh [--external-db] [--new-url] [--project NAME]
#
# SECURITY: while it runs, the stack is reachable from the internet.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(dirname "$here")"
env_file="$here/.env"
was_env="$here/was.env"
external_db=0; new_url=0; project="ssal-tamp"; timeout=90
while (( $# )); do
  case "$1" in
    --external-db) external_db=1 ;;
    --new-url) new_url=1 ;;
    --project) project="$2"; shift ;;
    *) echo "usage: $0 [--external-db] [--new-url] [--project NAME]" >&2; exit 2 ;;
  esac
  shift
done

die() { echo "error: $*" >&2; exit 1; }

env_value() {  # env_value FILE NAME -> value (quotes stripped), empty if missing
  [[ -f $1 ]] || return 0
  sed -n "s/^[[:space:]]*$2[[:space:]]*=\(.*\)$/\1/p" "$1" | tr -d '\r' | tail -n1 \
    | sed "s/^[\"']//; s/[\"']$//; s/^[[:space:]]*//; s/[[:space:]]*$//"
}

set_env_line() {  # set_env_line FILE NAME VALUE: replace NAME= line or append it
  local file="$1" name="$2" value="$3" tmp
  if [[ -f $file ]]; then
    tmp="$(mktemp)"
    awk -v name="$name" -v line="$name=$value" '
      { sub(/\r$/, "") }
      $0 ~ "^[[:space:]]*" name "[[:space:]]*=" { print line; found = 1; next }
      { print }
      END { if (!found) print line }
    ' "$file" > "$tmp"
    cat "$tmp" > "$file"
    rm -f "$tmp"
  else
    printf '%s=%s\n' "$name" "$value" > "$file"
  fi
}

# ---- preflight --------------------------------------------------------------------------
[[ -f $env_file ]] || die "deploy/.env not found. Copy deploy/.env.example to deploy/.env first."
[[ -z ${DEV_TUNNEL_URL:-} ]] || die "DEV_TUNNEL_URL is set in this shell and would override deploy/.env; unset it."

secret="$(env_value "$was_env" SESSION_SECRET)"
if [[ -z $secret ]]; then
  # 48 bytes from the kernel CSPRNG, base64url without padding (64 chars).
  set_env_line "$was_env" SESSION_SECRET "$(head -c 48 /dev/urandom | base64 | tr -d '\n=' | tr '+/' '-_')"
  echo "Generated SESSION_SECRET in deploy/was.env (value not shown)."
elif (( ${#secret} < 32 )); then
  die "SESSION_SECRET in deploy/was.env is shorter than 32 characters; prod (tunnel mode) refuses it."
fi
unset secret
for k in KAKAO_REST_API_KEY KAKAO_CLIENT_SECRET; do
  [[ -n "$(env_value "$was_env" "$k")" ]] \
    || die "tunnel mode runs APP_ENV=prod, which requires $k in deploy/was.env. Dev login is not available in this mode."
done
[[ -n "$(env_value "$was_env" KAKAO_ADMIN_KEY)" ]] \
  || echo "warning: KAKAO_ADMIN_KEY is empty: withdrawal will not call Kakao unlink and the unlink webhook will answer 401." >&2

compose=(docker compose -p "$project" -f "$here/docker-compose.yml" -f "$here/compose.dev.yml")
(( external_db )) && compose+=(-f "$root/DB/compose.external-db.yml")
compose+=(-f "$here/compose.tunnel.yml" --env-file "$env_file")
(( external_db )) && compose+=(--env-file "$root/DB/.env")

# ---- 1. cloudflared first (placeholder URL only for interpolation in this step) ----------
up=(up -d); (( new_url )) && up+=(--force-recreate)
DEV_TUNNEL_URL=https://pending.invalid "${compose[@]}" "${up[@]}" cloudflared
cid="$(DEV_TUNNEL_URL=https://pending.invalid "${compose[@]}" ps -q cloudflared | head -n1)"
[[ -n $cid ]] || die "cloudflared container is not running."

echo "Waiting for the quick-tunnel URL..."
url=""
for (( i = 0; i < timeout / 2; i++ )); do
  url="$(docker logs "$cid" 2>&1 | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -n1 || true)"
  [[ -n $url ]] && break
  sleep 2
done
[[ -n $url ]] || die "no trycloudflare.com URL in cloudflared logs after ${timeout}s (docker logs $cid)."

set_env_line "$env_file" DEV_TUNNEL_URL "$url"
echo "Wrote DEV_TUNNEL_URL=$url to deploy/.env"

# ---- 2. the rest of the stack -----------------------------------------------------------
"${compose[@]}" up -d --build

# A brand-new trycloudflare.com name can take a minute to resolve (negative DNS caching).
echo "Waiting until the public URL answers /api/health..."
ready=0
for (( i = 0; i < 24; i++ )); do
  if curl -fsS -m 10 -o /dev/null "$url/api/health" 2>/dev/null; then ready=1; break; fi
  sleep 5
done
(( ready )) || echo "warning: $url is not answering yet (DNS can lag); try again in a minute." >&2

cat <<EOF

Public URL (reachable from the INTERNET while this runs): $url

Kakao console (developers.kakao.com) - this URL changes on every new quick tunnel:
  Kakao Login > Redirect URI : $url/api/auth/kakao/callback
  Unlink webhook URL         : $url/api/auth/kakao/unlink-webhook

Stop (removes the public URL; keeps the database):
  ${compose[*]} down
EOF
