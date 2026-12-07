# ssal-tamp

One-time-QR stamp service. `was/` is the FastAPI backend, `page/` the React SPA, `deploy/`
the container stack. Design and API contract: [ARCHITECTURE.md](ARCHITECTURE.md).

```
browser ──► nginx (page image)  ── /          built SPA (fallback to index.html)
                               └─ /api/  ──► uvicorn (was image, not published) ──► MySQL
```

Everything is same-origin: nginx serves the SPA and proxies `/api/`, so the session cookie
needs no CORS. nginx adds the CSP and other security headers, rate limits by client IP and
writes an access log with QR tokens and OAuth codes masked.

## Run locally (dev profile)

Requires Docker with Compose v2.24 or later.

```sh
cp deploy/.env.example deploy/.env        # set the two MySQL passwords (URL-safe)
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env up -d --build
```

Then open <http://localhost:8080>. Startup order: `mysql` (healthy), then `migrate`
(`alembic upgrade head`, exits), then `was` (healthy), then `nginx`.

The dev profile sets `APP_ENV=dev`, `DEV_LOGIN_ENABLED=true` and
`PUBLIC_BASE_URL=http://localhost:8080`, so the demo works without Kakao keys:
`POST /api/auth/dev/login` logs in as any `kakao_id`. `deploy/was.env` is optional in dev.
Copy `deploy/was.env.example` to it only to add Kakao keys or other settings.
Use `localhost`, not `127.0.0.1`: the CSRF check trusts `PUBLIC_BASE_URL`'s origin. To use
`127.0.0.1`, set `ALLOWED_ORIGINS=http://127.0.0.1:8080` in `deploy/was.env`.

MySQL is also published on `127.0.0.1:3306` in dev, for running `was` or its tests on
the host (`was/.env.example`).

Useful commands (with `C="docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env"`):

```sh
$C ps
$C logs -f nginx was
$C exec nginx nginx -t
$C down            # keep the database volume
$C down -v         # also delete the database
```

### Seed a demo store and get its key

```sh
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env \
  exec was python -m ssal_tamp.scripts.seed --name "데모 카페" --goal 3 --cooldown-sec 0
```

This prints the store's `public_id` and a store key `sk_live_...`. The key is shown **once**
(only its SHA-256 is stored); run the command again for another store and key. Paste the key
into <http://localhost:8080/store> to issue QR codes, then open the QR URL (or scan it on a
phone on the same network) to claim a stamp.

### Smoke test

```sh
STORE_KEY=sk_live_... deploy/smoke-test.sh
```

The script walks the full flow through nginx with curl: health, security headers, dev login
cookie, QR issue, preview, claim with cookie and `Origin`, `/api/me/stamp-cards`, access-log
masking, `nginx -t` and finally the 429 rate limit (which blocks QR previews from your IP
for about 20 seconds). Seed with `--cooldown-sec 0` to rerun it right away.

## Production (prod profile)

```sh
cp deploy/.env.example deploy/.env        # strong MySQL passwords, SERVER_NAME, TLS_CERT_DIR
cp deploy/was.env.example deploy/was.env  # SESSION_SECRET (>= 32 chars), KAKAO_REST_API_KEY, KAKAO_CLIENT_SECRET
docker compose -f deploy/docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env up -d --build
```

- `APP_ENV=prod` and `DEV_LOGIN_ENABLED=false` are forced by `compose.prod.yml`. The app
  refuses to start without its prod secrets or with a non-https `PUBLIC_BASE_URL`.
- `PUBLIC_BASE_URL` is `https://$SERVER_NAME`. In the Kakao console, register exactly
  `https://$SERVER_NAME/api/auth/kakao/callback` as the Redirect URI.
- TLS: nginx listens on 443 (HTTP/2) with the certificate `$TLS_CERT_DIR/$TLS_CERT_FILE_NAME`
  and key `$TLS_CERT_DIR/$TLS_KEY_FILE_NAME`. nginx runs as uid 101, so the key must be
  readable by that uid (certbot's `privkey.pem` is root-only by default: copy it with
  `install -m 0640 -g 101`, or use a deploy hook). Port 80 redirects to HTTPS.
  Unknown SNI names are refused (`ssl_reject_handshake`). HSTS
  (`max-age=31536000; includeSubDomains`) is sent only on TLS responses.
- Reload certificates after renewal: `docker compose ... exec nginx nginx -s reload`.
- Secrets live only in `deploy/.env` and `deploy/was.env`, both gitignored.
- Images are tagged `ssal-tamp-was:local` / `ssal-tamp-web:local`. Set `IMAGE_TAG` to
  version them. For reproducible builds, pin the base images by digest.

### Behind Cloudflare

By default nginx rate-limits and logs the TCP peer address. If the site is proxied by
Cloudflare, that is a Cloudflare edge IP, so every visitor shares one limit. To take the
real client IP from `CF-Connecting-IP`, uncomment
`include /etc/nginx/snippets/realip-cloudflare.conf;` in `deploy/nginx/nginx.conf`. The
header is trusted only from Cloudflare's published ranges (`set_real_ip_from`; re-check
the list in that file against <https://www.cloudflare.com/ips/>). Enable it only when all
traffic goes through Cloudflare, and preferably firewall 80/443 to those ranges. On Docker
Desktop nginx sees the Docker gateway instead of the client, so per-IP limits are
effectively global there. A Linux host keeps the source address.

### Periodic cleanup

Expired QR tokens and sessions are deleted by `python -m ssal_tamp.scripts.cleanup` (from
the backend-stamps branch). The `cleanup` service (compose profile `tools`) runs it once.
Example host crontab, every 30 minutes:

```cron
*/30 * * * * cd /srv/ssal-tamp && docker compose -f deploy/docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env run --rm cleanup >> /var/log/ssal-tamp-cleanup.log 2>&1
```

## What nginx enforces

| | |
|---|---|
| SPA headers | `Content-Security-Policy: default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Permissions-Policy` (camera, microphone, geolocation, payment... off), COOP/CORP `same-origin` |
| Caching | `/assets/*` (content-hashed): `max-age=31536000, immutable`. `index.html` and SPA routes: `no-cache`. API: `no-store` (set by the backend) |
| Rate limits (per IP) | `POST /api/stamps/claim` 20/min, burst 10. `/api/public/qr/` 30/min, burst 10. `/api/auth/` (login, callback, logout, dev login) 20/min, burst 10. `/api/store/` 5/s, burst 20. Rest of `/api/` (and `GET /api/auth/me`, called on every page load) 10/s, burst 40. 64 connections per IP |
| Over the limit | `429` `{"error":{"code":"RATE_LIMITED","message":"..."}}` with `Retry-After: 10` |
| Bodies / timeouts | 16 KiB max body (`413` JSON envelope). Client header/body timeouts 10 s. Upstream connect 3 s, read 20 s. Requests are never retried upstream. A backend that is down returns a `503 SERVICE_UNAVAILABLE` JSON envelope |
| Backend trust | uvicorn runs with `--proxy-headers --forwarded-allow-ips=$BACKEND_SUBNET` (the nginx-was network only) and `--no-server-header`. nginx overwrites `X-Forwarded-For` |

### Logging

nginx writes JSON access logs to stdout (`docker compose logs nginx`). The request URI
is masked by a `map`:

| Request | Logged as |
|---|---|
| `/c/<token>` | `/c/[REDACTED]` |
| `/api/public/qr/<token>` | `/api/public/qr/[REDACTED]` |
| `/api/auth/kakao/callback?code=...&state=...` | `/api/auth/kakao/callback?[REDACTED]` |
| `/api/auth/kakao/login?next=/c/<token>` | `/api/auth/kakao/login?[REDACTED]` |

`Referer` and cookies are never logged. uvicorn's own access log is turned off
(`--no-access-log`) because it would print the preview path unmasked. Remaining caveat:
nginx *error*-level messages (for example "upstream timed out") include the raw request
line, so a failing `/api/public/qr/<token>` request can still put a token in the error log.
Those tokens expire within `QR_TOKEN_TTL_SECONDS` (5 minutes), and rate-limit events are
logged below the configured level, so they never appear.

## Development without Docker

See [`was/`](was/) (`uv run ...`, settings in `was/.env.example`) and
[`page/README.md`](page/README.md) (`npm run dev` proxies `/api` to `localhost:8000`, and
`npm run dev:mock` runs without a backend).

## Layout of `deploy/`

```
deploy/
├─ docker-compose.yml        base: mysql, migrate (one-shot), was, nginx, cleanup (profile tools)
├─ compose.dev.yml           HTTP on 127.0.0.1:8080, dev login, MySQL on 127.0.0.1:3306
├─ compose.prod.yml          80 -> 443 redirect, TLS, APP_ENV=prod
├─ .env.example              compose variables (copy to .env)
├─ was.env.example           backend secrets/settings (copy to was.env)
├─ smoke-test.sh             curl end-to-end check of the dev stack
└─ nginx/
   ├─ nginx.conf             log masking, rate-limit zones, HSTS map, upstream
   ├─ sites/dev.conf         dev server block
   ├─ templates/prod/        prod server blocks (envsubst: SERVER_NAME, TLS_*)
   └─ snippets/              app.conf (locations), spa-headers.conf, proxy-api.conf,
                             tls.conf, realip-cloudflare.conf (off by default)
```
