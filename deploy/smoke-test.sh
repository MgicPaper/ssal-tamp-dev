#!/usr/bin/env bash
# End-to-end smoke test of the running DEV stack, through nginx, with curl.
#
#   STORE_KEY=sk_live_... deploy/smoke-test.sh
#   BASE=http://192.168.0.10:8080 STORE_KEY=sk_live_... deploy/smoke-test.sh   # LAN mode
#
# BASE must equal the stack's PUBLIC_BASE_URL (http://localhost:8080 in dev,
# http://$DEV_LAN_HOST:$DEV_HTTP_PORT with compose.lan.yml): the claim's Origin header and
# the QR url check both use it.
#
# Run from the repo root after `up` + seeding (see README.md). Exercises: health, security
# headers, SPA fallback, dev login (cookie), QR issue with the store key, preview, claim
# with cookie + Origin, /api/me/stamp-cards, access-log masking, `nginx -t`, the 429 JSON
# rate limit (exhausts this IP's QR-preview budget for ~20 s), then account withdrawal
# with a fresh dev user. Seed the store with `--cooldown-sec 0` to
# re-run it back to back. Set COMPOSE_PROJECT if the stack is not project `ssal-tamp`.
set -euo pipefail

BASE="${BASE:-http://localhost:8080}"
BASE="${BASE%/}"
: "${STORE_KEY:?set STORE_KEY to the key printed by the seed step}"
# Containers are found by compose labels, so this works with every variant (bundled or
# external DB, with or without compose.lan.yml) without repeating its -f/--env-file list.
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

step "health"
curl -fsS "$BASE/api/health"; echo

step "security headers on /"
headers="$(curl -fsS -D - -o /dev/null "$BASE/")"
printf '%s\n' "$headers"
for h in content-security-policy referrer-policy x-content-type-options x-frame-options permissions-policy; do
  grep -qi "^$h:" <<<"$headers" || fail "missing $h on /"
done
grep -qi '^cache-control: no-cache' <<<"$headers" || fail "index.html is not no-cache"
grep -qi '^strict-transport-security:' <<<"$headers" && fail "HSTS must not be sent over plain HTTP"
asset="$(curl -fsS "$BASE/" | grep -o '/assets/[^"]*\.js' | head -n1)"
curl -fsS -D - -o /dev/null "$BASE$asset" | grep -i '^cache-control:'

step "dev login (cookie)"
curl -fsS -c "$JAR" -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d '{"kakao_id":"smoke-user","nickname":"smoke"}' "$BASE/api/auth/dev/login"; echo
grep -q '^#HttpOnly_' "$JAR" || fail "no HttpOnly session cookie set"
curl -fsS -b "$JAR" "$BASE/api/auth/me"; echo

step "issue QR with the store key"
issued="$(curl -fsS -H "X-Store-Key: $STORE_KEY" -H 'Content-Type: application/json' \
  -d '{"type":"accumulate","count":1}' "$BASE/api/store/qr-tokens")"
echo "$issued"
url="$(sed -n 's/.*"url":"\([^"]*\)".*/\1/p' <<<"$issued")"
token="${url##*/c/}"
[[ -n "$token" && "$token" != "$url" ]] || fail "could not parse token from $url"
# The QR must point at the origin we are testing through (PUBLIC_BASE_URL). With
# BASE=http://<lan-ip>:8080 this proves compose.lan.yml is active: a phone can open it.
[[ "$url" == "$BASE/c/"* ]] || fail "QR url $url does not start with $BASE/c/ (PUBLIC_BASE_URL mismatch)"
echo "ok: QR url starts with $BASE/c/"

step "SPA fallback for /c/<token>"
curl -fsS -o /dev/null -w '%{http_code} %{content_type}\n' "$BASE/c/$token"

step "preview"
curl -fsS "$BASE/api/public/qr/$token"; echo

step "claim (cookie + Origin)"
curl -fsS -b "$JAR" -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d "{\"token\":\"$token\"}" "$BASE/api/stamps/claim"; echo

step "claim without Origin is rejected (CSRF)"
curl -sS -o /dev/null -w '%{http_code}\n' -b "$JAR" -H 'Content-Type: application/json' \
  -d "{\"token\":\"$token\"}" "$BASE/api/stamps/claim"

step "/api/me/stamp-cards"
curl -fsS -b "$JAR" "$BASE/api/me/stamp-cards"; echo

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
for i in $(seq 1 25); do
  code="$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/api/public/qr/ratelimit-probe-$i")"
  if [[ "$code" == 429 ]]; then
    echo "request $i -> 429"
    curl -sS -D - "$BASE/api/public/qr/ratelimit-probe-x" | sed -n '1p;/^[Rr]etry-[Aa]fter/p;/^[Cc]ontent-[Tt]ype/p;$p'
    limited=1
    break
  fi
done
(( limited )) || fail "no 429 after 25 rapid requests"

# ---- Withdrawal (POST /api/me/withdraw). Runs last; uses a fresh kakao_id each run, so
# the store cooldown never blocks its claim. Does not touch the QR-preview budget above.
step "withdraw: fresh user logs in and claims once"
kid="smoke-withdraw-$(date +%s)-$RANDOM"
curl -fsS -c "$JAR2" -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d "{\"kakao_id\":\"$kid\",\"nickname\":\"withdraw\"}" "$BASE/api/auth/dev/login"; echo
issued="$(curl -fsS -H "X-Store-Key: $STORE_KEY" -H 'Content-Type: application/json' \
  -d '{"type":"accumulate","count":1}' "$BASE/api/store/qr-tokens")"
url="$(sed -n 's/.*"url":"\([^"]*\)".*/\1/p' <<<"$issued")"
wtoken="${url##*/c/}"
curl -fsS -b "$JAR2" -H "Origin: $BASE" -H 'Content-Type: application/json' \
  -d "{\"token\":\"$wtoken\"}" "$BASE/api/stamps/claim"; echo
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

printf '\nAll smoke checks passed.\n'
