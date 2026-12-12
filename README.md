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

### Register a store owner (`/admin`)

Owners manage their store at `/admin` (store keys, manual QR issuance with a reason, issuance
history, stats) through `/api/admin/*`. There is no self sign-up: the operator links an
owner to a store with `ssal_tamp.scripts.add_owner`. Unused QR tokens are kept 90 days so the
issuance history and stats stay complete (`cleanup --token-days`).

1. The owner logs in once with Kakao (any mode with real Kakao keys, e.g. tunnel mode), opens
   `/admin` and copies their user id shown there.
2. The operator links that id to a store. Use the same `-f`/`--env-file` list as the running
   stack (variant A/B, LAN or tunnel):

   ```sh
   # existing store (public_id is printed by the seed step and shown in /admin)
   docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env \
     exec was python -m ssal_tamp.scripts.add_owner --store <public_id> --user <id>

   # or create a new store owned by that user
   docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env \
     exec was python -m ssal_tamp.scripts.add_owner --create-store "<name>" --goal 10 --user <id>
   ```

3. The owner reloads `/admin` and sees the store. Store devices still issue QRs with their
   key (`POST /api/store/qr-tokens?state=auto`, or `?state=manual` with a `reason`).

nginx puts `/api/admin/` in the moderate API limit (10/s per IP, burst 40), never in the
strict login or store-device limits, with the usual 16 KiB body cap.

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

### 외부 https로 테스트하기 (Cloudflare Tunnel)

`deploy/compose.tunnel.yml`은 로컬 스택을 Cloudflare Tunnel로 **공개 https 주소**에 연결합니다.
휴대폰이 어느 네트워크에 있어도 접속되고(방화벽 설정 불필요), 카카오 Redirect URI를 평범한 https
주소로 등록할 수 있고, https 전용인 카카오 연결 해제 웹훅도 시험할 수 있으며, 운영과 같은
https 쿠키 동작(`Secure`, `__Host-` 접두사)을 미리 확인할 수 있습니다.

> **보안 경고:** 터널이 켜져 있는 동안 이 스택은 **인터넷 전체에서 접속 가능**합니다.
> 그래서 이 모드에서는 백엔드가 `APP_ENV=prod`로 돌아갑니다: `/api/docs`, dev 로그인,
> dev용 CSRF origin이 모두 꺼지고, 로그인은 **카카오 로그인만** 됩니다. nginx는 호스트 포트에
> 전혀 열리지 않고 cloudflared 컨테이너만 접근합니다. 테스트가 끝나면 바로 끄세요(아래 "끄기").

구성:
- `cloudflared` 서비스(`cloudflare/cloudflared:2026.11.2`)가 backend 네트워크로 `http://nginx:8080`에 전달합니다.
  TLS는 Cloudflare에서 끝나므로 nginx는 http이고 **HSTS를 보내지 않습니다**(trycloudflare.com이나
  개인 도메인을 개발 스택이 고정하지 않도록 의도한 설계. HSTS는 운영 TLS 서버 블록에서만).
- nginx는 이 모드에서만 `CF-Connecting-IP`를 신뢰하는데, TCP 상대가 backend 서브넷(=cloudflared)일
  때뿐입니다(`deploy/nginx/templates/tunnel/`). 그래서 IP별 rate limit과 액세스 로그가 실제
  방문자 IP 기준으로 동작합니다. 다른 모드에서는 이 설정이 꺼져 있습니다.
- prod 설정이라 `deploy/was.env`에 `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`이 있어야 하고
  `SESSION_SECRET`(32자 이상)이 필요합니다. 없으면 스크립트가 CSPRNG로 만들어 그 줄만 씁니다(값은 출력하지 않음).
  웹훅까지 시험하려면 `KAKAO_ADMIN_KEY`도 필요합니다.
- `compose.lan.yml`과 함께 쓰지 마세요.

#### A. Quick tunnel (기본, Cloudflare 계정 불필요)

주소(`https://<임의 단어>.trycloudflare.com`)가 **cloudflared를 새로 띄울 때마다 바뀝니다.**
스크립트가 cloudflared를 먼저 띄우고 로그에서 주소를 읽어 `deploy/.env`의 `DEV_TUNNEL_URL=` 줄만
바꾼 뒤 나머지 스택을 올립니다(`PUBLIC_BASE_URL`, `KAKAO_REDIRECT_URI`가 그 주소로 설정됨).
끝나면 카카오 콘솔에 등록할 Redirect URI와 웹훅 URL, 끄는 명령을 출력합니다.

```powershell
# 외부 DB(ssaltamp-mysql) 사용 시 -ExternalDb, 번들 MySQL이면 빼세요
powershell -ExecutionPolicy Bypass -File deploy\tunnel-up.ps1 -ExternalDb
```

(Linux/macOS/Git Bash: `deploy/tunnel-up.sh --external-db`.) 이미 cloudflared가 떠 있으면 같은
주소를 재사용합니다. 새 주소가 필요하면 `-NewUrl` / `--new-url`. 새 주소는 DNS 반영에 1분 정도
걸릴 수 있어 스크립트가 `/api/health` 응답을 기다립니다.

데모 매장 생성(이 모드의 파일 목록으로):

```sh
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml -f DB/compose.external-db.yml \
  -f deploy/compose.tunnel.yml --env-file deploy/.env --env-file DB/.env \
  exec was python -m ssal_tamp.scripts.seed --goal 3 --cooldown-sec 0
```

확인: `BASE=https://<tunnel> STORE_KEY=sk_live_... deploy/smoke-test.sh`. 이 모드에는 dev 로그인이
없으므로(`GET /api/auth/dev/status`가 404) 로그인·적립·탈퇴 단계는 건너뛰고, health, 보안 헤더(HSTS
없음), dev 로그인 404, QR 발급(주소가 `BASE`로 시작), 미리보기, 로그 마스킹, 429 JSON을 검사합니다.

#### B. Named tunnel (고정 주소, 본인 Cloudflare 계정과 도메인 필요)

1. Cloudflare 대시보드 > Zero Trust > Networks > Tunnels > Create a tunnel (Cloudflared)에서
   터널을 만들고 **토큰**을 복사합니다.
2. 그 터널의 Public Hostname에 예: `stamp-dev.example.com` → Service `HTTP`, URL `nginx:8080`을 추가합니다.
3. `deploy/.env`에 직접 씁니다(스크립트 불필요):
   ```
   TUNNEL_TOKEN=<토큰>
   DEV_TUNNEL_URL=https://stamp-dev.example.com
   ```
4. 실행 (`compose.tunnel-named.yml`을 `compose.tunnel.yml` 뒤에):
   ```sh
   docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml -f DB/compose.external-db.yml \
     -f deploy/compose.tunnel.yml -f deploy/compose.tunnel-named.yml \
     --env-file deploy/.env --env-file DB/.env up -d --build
   ```

주소가 고정이라 카카오 콘솔 등록을 한 번만 하면 됩니다. `TUNNEL_TOKEN`은 비밀값이니 공유하지 마세요.

### 고정 주소로 테스트하기 (Tailscale Funnel)

Cloudflare quick tunnel은 주소가 바뀌고 약 18시간 뒤 만료됩니다. Tailscale Funnel은 PC에 설치한
Tailscale이 `https://<PC이름>.<tailnet>.ts.net` 고정 https 주소로 `127.0.0.1:8080`(nginx)을 공개합니다.
터널 모드와 같은 prod 설정(dev 로그인·docs 꺼짐, 카카오 로그인만)이고 `compose.tunnel.yml`/`compose.lan.yml`과 함께 쓰지 마세요.

1. `winget install Tailscale.Tailscale` 후 로그인.
2. Tailscale 관리 콘솔 > DNS에서 **MagicDNS**와 **HTTPS Certificates**를 켭니다.
3. 처음 `tailscale funnel`을 실행하면 나오는 링크에서 이 tailnet의 Funnel을 허용합니다(1회).
4. `deploy/was.env`에 `SESSION_SECRET`(32자 이상)과 카카오 키가 있어야 합니다(`tunnel-up.ps1`을 한 번 돌리면 SESSION_SECRET을 만들어 줍니다).
5. 실행(코드를 고칠 때마다 같은 명령으로 재배포, 주소는 그대로):

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\funnel-up.ps1 -ExternalDb
   ```

   출력된 Redirect URI(`https://<name>.ts.net/api/auth/kakao/callback`)를 카카오 콘솔에 **한 번만** 등록합니다.
6. 끄기: `tailscale funnel --https=443 off` (그리고 필요하면 스크립트가 출력한 `docker compose ... down`).

Funnel이 켜져 있는 동안 앱은 인터넷에 공개됩니다. nginx는 호스트 루프백에만 열리고, 방문자 IP는 Tailscale이
붙인 `X-Forwarded-For`의 마지막 값만 신뢰합니다(`deploy/nginx/templates/funnel/`).

#### 카카오 콘솔 (터널 모드)

- Kakao Login > Redirect URI: `https://<tunnel>/api/auth/kakao/callback`. LAN 주소와 **함께**
  등록할 수 있습니다(카카오 한도 최대 10개). Quick tunnel은 주소가 바뀔 때마다 새로 등록해야 하니,
  쓰지 않는 옛 주소는 지워 한도를 넘지 않게 하세요.
- 연결 해제 웹훅 URL: `https://<tunnel>/api/auth/kakao/unlink-webhook`. `deploy/was.env`에
  `KAKAO_ADMIN_KEY`가 있어야 합니다(없으면 웹훅이 401을 반환).

#### 끄기

스크립트가 마지막에 출력한 명령, 또는 같은 파일 목록으로 `down`을 실행합니다(DB 데이터는 유지):

```sh
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml -f DB/compose.external-db.yml \
  -f deploy/compose.tunnel.yml --env-file deploy/.env --env-file DB/.env down
```

공개 주소만 바로 끊으려면 `... stop cloudflared`. 그 뒤 평소 dev/LAN 명령으로 다시 올리면 됩니다.
`down` 없이 dev/LAN으로 바로 전환하면 cloudflared가 남을 수 있으므로 그때는 `up`에
`--remove-orphans`를 붙이세요. 남은 cloudflared가 있더라도 dev/LAN의 nginx는 Cloudflare를 거친 요청
(`CF-Connecting-IP` 헤더)을 403으로 거부해, dev 로그인이 인터넷에 노출되지 않습니다.

## Railway (hosted)

Railway project `ssal-tamp` (environment `production`, region Southeast Asia / Singapore),
deployed from this repo's `main` branch. Public URL:
**https://ssal-tamp.up.railway.app**

| Service | Source | Settings | Public |
|---|---|---|---|
| `mysql` | image `mysql:8.4` + volume at `/var/lib/mysql` | start: `docker-entrypoint.sh mysqld --datadir=/var/lib/mysql` + the same charset / UTC / skip-name-resolve flags as `DB/` + `--performance-schema=OFF` (see below). Passwords generated by Railway (`${{secret(40)}}`) | no |
| `was` | repo, root `/was`, `Dockerfile` | pre-deploy `alembic upgrade head`, start `python -m ssal_tamp.serve` (dual-stack socket), healthcheck `/api/health` | no |
| `web` | repo, `RAILWAY_DOCKERFILE_PATH=deploy/railway/web.Dockerfile` | nginx + SPA, `PORT=8080`, `WAS_HOST=${{was.RAILWAY_PRIVATE_DOMAIN}}`, healthcheck `/api/health` (through was) | **yes** |
| `cleanup` | repo, root `/was` | cron `0 19 * * *` (04:00 KST), `python -m ssal_tamp.scripts.cleanup` | no |

- A push to `main` redeploys only the services whose files changed (watch paths: `/was/**`
  for was/cleanup; `/page/**`, `/deploy/nginx/**`, `/deploy/railway/**` for web).
- `was` runs as `APP_ENV=prod` (no `/api/docs`, no dev login, `__Host-` cookies).
  `PUBLIC_BASE_URL` / `KAKAO_REDIRECT_URI` reference `${{web.RAILWAY_PUBLIC_DOMAIN}}`;
  `DATABASE_URL` references the mysql service's variables. `SESSION_SECRET` is generated by
  Railway. The Kakao keys were copied from `deploy/was.env`. `cleanup` references was's
  variables.
- `mysql` start command, exactly:
  `docker-entrypoint.sh mysqld --datadir=/var/lib/mysql --character-set-server=utf8mb4 --collation-server=utf8mb4_0900_ai_ci --default-time-zone=+00:00 --skip-name-resolve --performance-schema=OFF`.
  The data lives directly in the volume root `/var/lib/mysql`. **Never point `--datadir` at a
  subfolder such as `/var/lib/mysql/data`:** MySQL then initializes a new empty database there,
  and afterwards the original one refuses to start because InnoDB finds the same tablespaces in
  both places. A start command only takes effect on the next deploy, so read it back before
  redeploying.
- `--performance-schema=OFF` cuts the DB's memory from about 515 MB to about 230 MB (applied
  2026-12-12). Nothing in the app reads `performance_schema` or `sys`. To turn it back on,
  drop that flag and redeploy mysql.
- The trial plan has no volume backups. Before changing the mysql service, dump it to the
  gitignored `DB/backup/` (needs the SSH key described below; the password stays inside the container):

  ```sh
  railway ssh --service mysql -- 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --single-transaction --routines --triggers --no-tablespaces --set-gtid-purged=OFF --databases "$MYSQL_DATABASE" | gzip | base64 -w 76' \
    | tr -d '\r' | base64 -d | gunzip > DB/backup/railway-prod_$(date +%Y%m%d-%H%M%S).sql
  tail -1 DB/backup/railway-prod_*.sql   # must end with "-- Dump completed on ..."
  ```

  base64 keeps the stream intact through the SSH session. Restore into a throwaway local
  container to check a dump, never straight into production.
- Client IP: Railway's edge overwrites `X-Real-IP` with the visitor address (verified with a
  spoofed header), and `deploy/railway/nginx/site.conf.template` uses it for rate limits and
  the access log.
- Service settings that the CLI's `environment edit` did not apply were set through the
  GraphQL API (`railway api 'mutation { serviceInstanceUpdate(...) }'`).

Register a store owner on Railway (after that person has logged in once with Kakao; get
their user id from `GET /api/auth/me`). `railway ssh` needs an SSH key registered with
Railway once (`ssh-keygen -t ed25519`, then `railway ssh keys add`):

```sh
railway ssh --service was -- python -m ssal_tamp.scripts.add_owner --create-store "가게 이름" --goal 10 --cooldown 30 --user <user id>
# --cooldown: seconds before the same customer can stamp again at this store (default 600)
```

Logs: `railway logs --service web` (masked access log), `railway logs --service was`.

## Kakao console (developers.kakao.com)

Settings the backend needs, per environment. Keys go in `deploy/was.env` (gitignored).

| Console item | Where it goes |
|---|---|
| App Keys > REST API key | `KAKAO_REST_API_KEY` |
| Kakao Login > Security > Client Secret (status "enabled") | `KAKAO_CLIENT_SECRET` |
| App Keys > **Admin key** (server-side only, never in the SPA) | `KAKAO_ADMIN_KEY`. Used to call the unlink API on withdrawal and to verify the unlink webhook (`Authorization: KakaoAK <admin key>`). Set `KAKAO_WEBHOOK_ADMIN_KEY` only if the webhook uses a different primary admin key |
| App ID (optional) | `KAKAO_APP_ID`; webhook calls for another app are ignored |
| Kakao Login > **Redirect URI** | Railway: `https://ssal-tamp.up.railway.app/api/auth/kakao/callback`. prod: `https://$SERVER_NAME/api/auth/kakao/callback`. dev: `http://localhost:8080/api/auth/kakao/callback`. LAN mode: `http://<LAN IP>:8080/api/auth/kakao/callback` (re-register when the IP changes). Tunnel mode: `https://<tunnel>/api/auth/kakao/callback`. Up to 10 URIs can be registered side by side |
| Kakao Login > **Unlink webhook URL** (연결 해제 웹훅) | `https://$SERVER_NAME/api/auth/kakao/unlink-webhook`, or `https://<tunnel>/api/auth/kakao/unlink-webhook` to test it locally through the tunnel |

- Whether Kakao accepts a private-IP `http://` Redirect URI for LAN mode must be confirmed
  in the console. If it does not, test on the phone with dev login instead (LAN mode
  enables it), which needs no Kakao settings at all.
- The unlink webhook is called by Kakao's servers, so it only works on a publicly
  reachable https URL (prod, or tunnel mode locally). Kakao expects `200` within 3 seconds. nginx gives it its own rate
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
├─ compose.tunnel.yml        after compose.dev.yml: cloudflared quick tunnel, APP_ENV=prod, nginx unpublished
├─ compose.tunnel-named.yml  after compose.tunnel.yml: named tunnel via TUNNEL_TOKEN
├─ tunnel-up.ps1 / .sh       start quick tunnel, write DEV_TUNNEL_URL, bring the stack up
├─ .env.example              compose variables (copy to .env)
├─ was.env.example           backend secrets/settings (copy to was.env)
├─ smoke-test.sh             curl end-to-end check (dev, LAN or tunnel BASE)
└─ nginx/
   ├─ nginx.conf             log masking, rate-limit zones, HSTS map, upstream
   ├─ sites/dev.conf         dev/LAN server block (refuses requests that came via Cloudflare)
   ├─ templates/prod/        prod server blocks (envsubst: SERVER_NAME, TLS_*)
   ├─ templates/tunnel/      tunnel server block, trusts CF-Connecting-IP from BACKEND_SUBNET
   └─ snippets/              app.conf (locations), spa-headers.conf, proxy-api.conf,
                             tls.conf, realip-cloudflare.conf (off by default)
```
