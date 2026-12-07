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

Requires Docker with Compose v2.24 or later. There are two ways to provide MySQL.

**A. External DB (the separately managed `ssaltamp-mysql` container, see [DB/README.md](DB/README.md)).**
App rebuilds and `down -v` of the app stack never touch its data.

```sh
cp DB/.env.example DB/.env                # first time: MYSQL_ROOT_PASSWORD, MYSQL_APP_PASSWORD (URL-safe)
cp deploy/.env.example deploy/.env        # first time
docker compose -f DB/docker-compose.yml --env-file DB/.env up -d
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml -f DB/compose.external-db.yml \
  --env-file deploy/.env --env-file DB/.env up -d --build
```

For phone testing insert `-f deploy/compose.lan.yml` right after `compose.dev.yml`
(see "휴대폰으로 테스트하기 (LAN)"):

```sh
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml -f deploy/compose.lan.yml \
  -f DB/compose.external-db.yml --env-file deploy/.env --env-file DB/.env up -d --build
```

`DB/.env` comes second, so its values win over `deploy/.env`; `DATABASE_URL` is built from
`MYSQL_APP_*` in `DB/.env`. `deploy/.env` must still define `MYSQL_PASSWORD` and
`MYSQL_ROOT_PASSWORD` (any value) because the base file requires them; the bundled `mysql`
service itself is not started.

**B. Bundled DB (the `mysql` service and `mysql-data` volume of this stack).**

```sh
cp deploy/.env.example deploy/.env        # set the two MySQL passwords (URL-safe)
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env up -d --build
```

Then open <http://localhost:8080>. Startup order: the database (healthy, bundled variant),
then `migrate` (`alembic upgrade head`, exits), then `was` (healthy), then `nginx`.
The commands below use variant B's `-f`/`--env-file` list; with the external DB, use the
list from variant A instead.

The dev profile sets `APP_ENV=dev`, `DEV_LOGIN_ENABLED=true` and
`PUBLIC_BASE_URL=http://localhost:8080`, so the demo works without Kakao keys:
`POST /api/auth/dev/login` logs in as any `kakao_id`. `deploy/was.env` is optional in dev.
Copy `deploy/was.env.example` to it only to add Kakao keys or other settings.
Use `localhost`, not `127.0.0.1`: the CSRF check trusts `PUBLIC_BASE_URL`'s origin. To use
`127.0.0.1`, set `ALLOWED_ORIGINS=http://127.0.0.1:8080` in `deploy/was.env`.

With the bundled DB, MySQL is also published on `127.0.0.1:3306` in dev, for running
`was` or its tests on the host (`was/.env.example`). The external DB is on the same port.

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
masking, `nginx -t`, the 429 rate limit (which blocks QR previews from your IP for about
20 seconds) and finally account withdrawal: a fresh dev user claims once, withdraws (`204`),
its old cookie gets `401` on `/api/auth/me`, and logging in again with the same `kakao_id`
shows no stamp cards. It finds the containers by compose labels, so it works with either
DB variant. Seed with `--cooldown-sec 0` to rerun it right away.

### 휴대폰으로 테스트하기 (LAN)

기본 dev 모드는 QR에 `http://localhost:8080/c/...`를 넣고 nginx도 `127.0.0.1`에만 열기 때문에
휴대폰으로 찍으면 접속되지 않습니다. LAN 모드(`deploy/compose.lan.yml`)는 QR 주소를 PC의
사설 IP(`http://<PC IP>:8080/c/...`)로 바꾸고 nginx를 모든 인터페이스(`0.0.0.0:8080`)에 엽니다.

> **보안 경고:** LAN 모드가 켜져 있는 동안에는 같은 Wi-Fi의 **누구나** 이 앱에 접속할 수 있고,
> `POST /api/auth/dev/login`(아무 사용자로나 로그인)도 열려 있습니다. 집이나 믿을 수 있는
> 네트워크에서만 쓰고, 카페·회사 공용 Wi-Fi에서는 쓰지 마세요. 테스트가 끝나면 바로 끄세요(아래 참고).

1. **PC와 휴대폰을 같은 Wi-Fi에 연결합니다.** 공유기의 "클라이언트 격리(AP isolation /
   무선 격리)"가 켜져 있으면 기기끼리 통신할 수 없으니 꺼야 합니다(게스트 Wi-Fi는 보통 켜져 있음).
   Windows에서 이 Wi-Fi가 **개인 네트워크**로 설정돼 있어야 합니다
   (설정 > 네트워크 및 인터넷 > Wi-Fi > 연결된 네트워크 속성 > "개인 네트워크",
   확인: `Get-NetConnectionProfile`의 `NetworkCategory`가 `Private`).

2. **PC의 LAN IP를 `deploy/.env`에 기록합니다.** 스크립트는 연결된 실제 Wi-Fi/이더넷 어댑터의
   사설 IPv4만 고르고 vEthernet(WSL/Hyper-V), Docker, VirtualBox, VPN(Cloudflare WARP 등)은
   건너뜁니다. `-Write`는 `deploy/.env`의 `DEV_LAN_HOST=` 줄만 바꾸거나 추가합니다.

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\lan-ip.ps1 -Write
   ```

   (Linux/macOS/Git Bash: `deploy/lan-ip.sh --write`.) IP는 DHCP로 바뀔 수 있습니다.
   다른 Wi-Fi에 붙었거나 재부팅 후 휴대폰에서 접속이 안 되면 스크립트를 다시 실행하고
   3번 명령을 다시 실행하세요(QR 주소가 새 IP로 바뀜).

3. **LAN override를 dev 뒤에 붙여 실행합니다.**

   ```sh
   docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml -f deploy/compose.lan.yml --env-file deploy/.env up -d --build
   ```

   `PUBLIC_BASE_URL`과 `KAKAO_REDIRECT_URI`가 `http://$DEV_LAN_HOST:8080`으로 바뀌고,
   사설 IP에서도 dev 로그인이 동작하도록 `DEV_LOGIN_ALLOW_PRIVATE_NETWORK=true`가 설정됩니다.
   PC 브라우저의 `http://localhost:8080`도 계속 동작합니다(`ALLOWED_ORIGINS`). 다만 로그인 후
   리다이렉트는 LAN 주소로 가므로 PC에서도 `http://<PC IP>:8080`으로 여는 편이 헷갈리지 않습니다.
   이 모드에서는 `deploy/was.env`의 `ALLOWED_ORIGINS`가 무시됩니다. 카카오 로그인까지
   테스트하려면 카카오 콘솔에 `http://<PC IP>:8080/api/auth/kakao/callback`을 Redirect URI로
   등록해야 합니다(아래 "Kakao console" 참고). 카카오가 사설 IP의 http Redirect URI를
   받아 주는지는 콘솔에서 직접 확인해야 하며, 안 되면 dev 로그인으로 테스트하세요.

4. **Windows 방화벽에서 8080 인바운드를 "개인" 프로필에만 허용합니다** (관리자 PowerShell):

   ```powershell
   New-NetFirewallRule -DisplayName "ssal-tamp dev 8080 (LAN)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8080 -Profile Private
   ```

   테스트가 끝나면 규칙을 지웁니다:

   ```powershell
   Remove-NetFirewallRule -DisplayName "ssal-tamp dev 8080 (LAN)"
   ```

   `DEV_HTTP_PORT`를 바꿨다면 `-LocalPort`도 같은 값으로 바꾸세요.

5. **확인:** 휴대폰 브라우저에서 `http://<PC IP>:8080`을 열고, PC에서 `/store` 페이지로 QR을
   발급해 휴대폰 카메라로 찍습니다. curl로 전체 흐름을 확인하려면
   `BASE=http://<PC IP>:8080 STORE_KEY=sk_live_... deploy/smoke-test.sh` (QR 주소가 `BASE`로
   시작하는지도 검사합니다).

**끄기:** LAN override 없이 다시 실행하면 nginx가 `127.0.0.1`에만 열리고 QR도 `localhost`로
돌아갑니다. 방화벽 규칙도 지우세요.

```sh
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env up -d
```

## Kakao console (developers.kakao.com)

Settings the backend needs, per environment. Keys go in `deploy/was.env` (gitignored).

| Console item | Where it goes |
|---|---|
| App Keys > REST API key | `KAKAO_REST_API_KEY` |
| Kakao Login > Security > Client Secret (status "enabled") | `KAKAO_CLIENT_SECRET` |
| App Keys > **Admin key** (server-side only, never in the SPA) | `KAKAO_ADMIN_KEY`. Used to call the unlink API on withdrawal and to verify the unlink webhook (`Authorization: KakaoAK <admin key>`). Set `KAKAO_WEBHOOK_ADMIN_KEY` only if the webhook uses a different primary admin key |
| App ID (optional) | `KAKAO_APP_ID`; webhook calls for another app are ignored |
| Kakao Login > **Redirect URI** | prod: `https://$SERVER_NAME/api/auth/kakao/callback`. dev: `http://localhost:8080/api/auth/kakao/callback`. LAN mode: `http://<LAN IP>:8080/api/auth/kakao/callback` (re-register when the IP changes) |
| Kakao Login > **Unlink webhook URL** (연결 해제 웹훅) | `https://$SERVER_NAME/api/auth/kakao/unlink-webhook` |

- Whether Kakao accepts a private-IP `http://` Redirect URI for LAN mode must be confirmed
  in the console. If it does not, test on the phone with dev login instead (LAN mode
  enables it), which needs no Kakao settings at all.
- The unlink webhook is called by Kakao's servers, so it only works on a publicly
  reachable URL (prod). Kakao expects `200` within 3 seconds. nginx gives it its own rate
  limit (30/s per IP, burst 60), separate from the browser login budget, and masks its
  query string (`user_id`) in the access log.

## Production (prod profile)

```sh
cp deploy/.env.example deploy/.env        # strong MySQL passwords, SERVER_NAME, TLS_CERT_DIR
cp deploy/was.env.example deploy/was.env  # SESSION_SECRET (>= 32 chars), KAKAO_REST_API_KEY, KAKAO_CLIENT_SECRET, KAKAO_ADMIN_KEY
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
| Rate limits (per IP) | `POST /api/stamps/claim` 20/min, burst 10. `/api/public/qr/` 30/min, burst 10. `/api/auth/` (login, callback, logout, dev login) 20/min, burst 10. `/api/auth/kakao/unlink-webhook` (Kakao's servers) 30/s, burst 60. `/api/store/` 5/s, burst 20. Rest of `/api/` (and `GET /api/auth/me` and `GET /api/auth/dev/status`, called on every page load) 10/s, burst 40. 64 connections per IP |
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
| `/api/auth/kakao/unlink-webhook?user_id=...` | `/api/auth/kakao/unlink-webhook?[REDACTED]` |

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
├─ compose.lan.yml           after compose.dev.yml: 0.0.0.0:8080, QR urls on the PC's LAN IP
├─ lan-ip.ps1 / lan-ip.sh    print the LAN IP, -Write/--write sets DEV_LAN_HOST in .env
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
