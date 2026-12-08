#!/usr/bin/env bash
# End-to-end smoke test of the running stack, through nginx, with curl.
#
#   STORE_KEY=sk_live_... deploy/smoke-test.sh                                          # dev
#   BASE=http://192.168.0.10:8080 STORE_KEY=sk_live_... deploy/smoke-test.sh            # LAN mode
#   BASE=https://xyz.trycloudflare.com STORE_KEY=sk_live_... deploy/smoke-test.sh       # tunnel mode
#
# BASE must equal the stack's PUBLIC_BASE_URL (http://localhost:8080 in dev,
# http://$DEV_LAN_HOST:$DEV_HTTP_PORT with compose.lan.yml, $DEV_TUNNEL_URL with
# compose.tunnel.yml): the claim's Origin header and the QR url check both use it.
#
# Run from the repo root after `up` + seeding (see README.md). Always checks: health,
# security headers (HSTS must be absent unless EXPECT_HSTS=1, i.e. the prod TLS server),
# SPA fallback, QR issue with the store key (url starts with BASE), preview, access-log
# masking, `nginx -t` and the 429 JSON rate limit (exhausts this IP's QR-preview budget for
# ~20 s). When dev login is available (GET /api/auth/dev/status is 200) it also runs dev
# login, claim with cookie + Origin, /api/me/stamp-cards and account withdrawal. In tunnel
# mode (APP_ENV=prod) dev/status is 404, so those steps are skipped.
# Seed the store with `--cooldown-sec 0` to re-run it back to back.
# Set COMPOSE_PROJECT if the stack is not compose project `ssal-tamp`.
set -euo pipefail

BASE="${BASE:-http://localhost:8080}"
BASE="${BASE%/}"
EXPECT_HSTS="${EXPECT_HSTS:-0}"
: "${STORE_KEY:?set STORE_KEY to the key printed by the seed step}"
# Containers are found by compose labels, so this works with every variant (bundled or
# external DB, LAN or tunnel) without repeating its -f/--env-file list.
PROJECT="${COMPOSE_PROJECT:-ssal-tamp}"
container() {
  local id
  id="$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.service=$1" | head -n1)"
  [[ -n $id ]] || fail "no running '$1' container in compose project '$PROJECT'"
  echo "$id"
}
JAR="$(mktemp)"; JAR2="$(mktemp)"; JAR_OLD="$(mktemp)"
trap 'rm -f "$JAR" "$JAR2" "$JAR_OLD"' EXIT

step() { printf '\n== %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
skip() { printf '\n== SKIP: %s\n' "$*"; }

# Issue a QR with the store key (`?state=auto`, ARCHITECTURE.md 3-1); sets $url and $token.
issue_qr() {
  local issued
  issued="$(curl -fsS -H "X-Store-Key: $STORE_KEY" -H 'Content-Type: application/json' \
    -d '{"type":"accumulate","count":1}' "$BASE/api/store/qr-tokens?state=auto")"
  echo "$issued"
  grep -q '"state":"auto"' <<<"$issued" || fail "auto issuance response lacks \"state\":\"auto\""
  url="$(sed -n 's/.*"url":"\([^"]*\)".*/\1/p' <<<"$issued")"
  token="${url##*/c/}"
  [[ -n "$token" && "$token" != "$url" ]] || fail "could not parse token from $url"
}

step "health"
curl -fsS "$BASE/api/health"; echo

step "security headers on /"
headers="$(curl -fsS -D - -o /dev/null "$BASE/")"
printf '%s\n' "$headers"
for h in content-security-policy referrer-policy x-content-type-options x-frame-options permissions-policy; do
  grep -qi "^$h:" <<<"$headers" || fail "missing $h on /"
done
grep -qi '^cache-control: no-cache' <<<"$headers" || fail "index.html is not no-cache"
if [[ $EXPECT_HSTS == 1 ]]; then
  grep -qi '^strict-transport-security:' <<<"$headers" || fail "HSTS expected (EXPECT_HSTS=1) but missing"
else
  # dev / LAN (plain http) and tunnel mode (TLS ends at Cloudflare; nginx is plain http and
  # deliberately sends no HSTS, so a trycloudflare.com or personal domain is never pinned).
  grep -qi '^strict-transport-security:' <<<"$headers" && fail "unexpected HSTS (set EXPECT_HSTS=1 for prod)"
fi
asset="$(curl -fsS "$BASE/" | grep -o '/assets/[^"]*\.js' | head -n1)"
curl -fsS -D - -o /dev/null "$BASE$asset" | grep -i '^cache-control:'

step "dev login available? (GET /api/auth/dev/status)"
dev_status="$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/api/auth/dev/status")"
case "$dev_status" in
  200) DEV_LOGIN=1; echo "200: dev login on, running the login/claim/withdraw steps" ;;
  404) DEV_LOGIN=0; echo "404: dev login off (prod/tunnel mode), skipping login/claim/withdraw" ;;
  *)   fail "GET /api/auth/dev/status returned $dev_status" ;;
esac

if (( DEV_LOGIN )); then
  step "dev login (cookie)"
  curl -fsS -c "$JAR" -H "Origin: $BASE" -H 'Content-Type: application/json' \
    -d '{"kakao_id":"smoke-user","nickname":"smoke"}' "$BASE/api/auth/dev/login"; echo
  grep -q '^#HttpOnly_' "$JAR" || fail "no HttpOnly session cookie set"
  curl -fsS -b "$JAR" "$BASE/api/auth/me"; echo
else
  step "dev login is not reachable"
  code="$(curl -sS -o /dev/null -w '%{http_code}' -H "Origin: $BASE" -H 'Content-Type: application/json' \
    -d '{"kakao_id":"smoke-user"}' "$BASE/api/auth/dev/login")"
  [[ "$code" == 404 ]] || fail "POST /api/auth/dev/login returned $code, expected 404"
  echo "404"
fi

step "issue QR with the store key"
issue_qr
# The QR must point at the origin we are testing through (PUBLIC_BASE_URL): with a LAN or
# tunnel BASE this proves the override is active and a phone can open it.
[[ "$url" == "$BASE/c/"* ]] || fail "QR url $url does not start with $BASE/c/ (PUBLIC_BASE_URL mismatch)"
echo "ok: QR url starts with $BASE/c/"

step "manual QR issuance with a reason (?state=manual)"
manual="$(curl -fsS -H "X-Store-Key: $STORE_KEY" -H 'Content-Type: application/json' \
  -d '{"type":"accumulate","count":1,"reason":"smoke test: card terminal offline"}' \
  "$BASE/api/store/qr-tokens?state=manual" | sed -E 's#/c/[A-Za-z0-9_-]+#/c/<token>#')"
echo "$manual"
grep -q '"state":"manual"' <<<"$manual" || fail "manual issuance response lacks \"state\":\"manual\""

step "manual issuance without a reason -> 422 VALIDATION_ERROR"
resp="$(curl -sS -w '\n%{http_code}' -H "X-Store-Key: $STORE_KEY" -H 'Content-Type: application/json' \
  -d '{"type":"accumulate","count":1}' "$BASE/api/store/qr-tokens?state=manual")"
code="${resp##*$'\n'}"; body="${resp%$'\n'*}"
echo "$code $body"
[[ "$code" == 422 ]] || fail "manual without reason returned $code, expected 422"
grep -q '"code":"VALIDATION_ERROR"' <<<"$body" || fail "manual without reason: not a VALIDATION_ERROR envelope"

step "SPA fallback for /c/<token>"
curl -fsS -o /dev/null -w '%{http_code} %{content_type}\n' "$BASE/c/$token"

step "preview"
curl -fsS "$BASE/api/public/qr/$token"; echo

if (( DEV_LOGIN )); then
  step "claim (cookie + Origin)"
  curl -fsS -b "$JAR" -H "Origin: $BASE" -H 'Content-Type: application/json' \
    -d "{\"token\":\"$token\"}" "$BASE/api/stamps/claim"; echo

  step "claim without Origin is rejected (CSRF)"
  curl -sS -o /dev/null -w '%{http_code}\n' -b "$JAR" -H 'Content-Type: application/json' \
    -d "{\"token\":\"$token\"}" "$BASE/api/stamps/claim"

  step "/api/me/stamp-cards"
  curl -fsS -b "$JAR" "$BASE/api/me/stamp-cards"; echo
else
  skip "claim and /api/me/stamp-cards (need a session; no dev login in this mode)"
fi

step "access log masks the token"
sleep 1
logs="$(docker logs "$(container nginx)" 2>/dev/null)"
grep -F "$token" <<<"$logs" && fail "token found in nginx access log"
grep -F '/c/[REDACTED]' <<<"$logs" | tail -n1
grep -F '/api/public/qr/[REDACTED]' <<<"$logs" | tail -n1
docker logs "$(container was)" 2>&1 | grep -F "$token" && fail "token found in was log"
echo "ok: token not present in nginx or was logs"

step "nginx -t"
docker exec "$(container nginx)" nginx -t

step "rate limit -> 429 JSON"
limited=0
for i in $(seq 1 40); do
  # Keep the 429 response itself: over a slow link (tunnel) the bucket may already have
  # refilled by the time a follow-up request is sent.
  resp="$(curl -sS -D - "$BASE/api/public/qr/ratelimit-probe-$i")"
  if [[ "$(head -n1 <<<"$resp")" == *" 429"* ]]; then
    echo "request $i -> 429"
    sed -n '1p;/^[Rr]etry-[Aa]fter/p;/^[Cc]ontent-[Tt]ype/p;$p' <<<"$resp"
    grep -q '"code":"RATE_LIMITED"' <<<"$resp" || fail "429 body is not the RATE_LIMITED envelope"
    limited=1
    break
  fi
done
(( limited )) || fail "no 429 after 40 rapid requests"

if (( DEV_LOGIN )); then
  # ---- Withdrawal (POST /api/me/withdraw). Uses a fresh kakao_id each run, so the store
  # cooldown never blocks its claim. Does not touch the QR-preview budget above.
  step "withdraw: fresh user logs in and claims once"
  kid="smoke-withdraw-$(date +%s)-$RANDOM"
  curl -fsS -c "$JAR2" -H "Origin: $BASE" -H 'Content-Type: application/json' \
    -d "{\"kakao_id\":\"$kid\",\"nickname\":\"withdraw\"}" "$BASE/api/auth/dev/login"; echo
  issue_qr >/dev/null
  curl -fsS -b "$JAR2" -H "Origin: $BASE" -H 'Content-Type: application/json' \
    -d "{\"token\":\"$token\"}" "$BASE/api/stamps/claim"; echo
  cards="$(curl -fsS -b "$JAR2" "$BASE/api/me/stamp-cards")"
  echo "$cards"
  [[ "$cards" != "[]" ]] || fail "expected a stamp card before withdrawal"

  step "withdraw -> 204"
  cp "$JAR2" "$JAR_OLD"   # keep the pre-withdrawal cookie to prove it is revoked server-side
  code="$(curl -sS -o /dev/null -w '%{http_code}' -b "$JAR2" -c "$JAR2" -H "Origin: $BASE" \
    -H 'Content-Type: application/json' -d '{"confirm":true}' "$BASE/api/me/withdraw")"
  [[ "$code" == 204 ]] || fail "withdraw returned $code, expected 204"
  echo "204"

  step "withdraw: /api/auth/me is 401 (old session cookie revoked)"
  code="$(curl -sS -o /dev/null -w '%{http_code}' -b "$JAR_OLD" "$BASE/api/auth/me")"
  [[ "$code" == 401 ]] || fail "/api/auth/me with the old cookie returned $code, expected 401"
  echo "401"

  step "withdraw: same kakao_id logs in again as a new, empty user"
  : > "$JAR2"
  curl -fsS -c "$JAR2" -H "Origin: $BASE" -H 'Content-Type: application/json' \
    -d "{\"kakao_id\":\"$kid\",\"nickname\":\"withdraw\"}" "$BASE/api/auth/dev/login"; echo
  cards="$(curl -fsS -b "$JAR2" "$BASE/api/me/stamp-cards")"
  echo "$cards"
  [[ "$cards" == "[]" ]] || fail "expected no stamp cards after re-login, got $cards"
else
  skip "withdrawal (needs dev login)"
fi

printf '\nAll smoke checks passed.\n'
