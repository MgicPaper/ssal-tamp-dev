# 진행 상황

> 최종 갱신: 2026-12-12 · 기준 커밋: `main` (이 문서를 추가한 커밋)
> 설계·API 계약의 기준 문서는 [`ARCHITECTURE.md`](ARCHITECTURE.md), 실행 방법은 [`README.md`](README.md), 개발 DB는 [`DB/README.md`](DB/README.md).

## 한눈에 보기

| 영역 | 상태 | 검증 |
|---|---|---|
| 백엔드 (`was/`, FastAPI) | ✅ 데모 범위 완료 | pytest 391개 통과, ruff clean |
| 프론트엔드 (`page/`, React) | ✅ 데모 범위 완료 | typecheck · lint · build 통과, mock 브라우저 검사 |
| 배포 (`deploy/`, nginx + compose) | ✅ dev / LAN / tunnel / prod 구성 | smoke test 통과 (LAN, tunnel) |
| 개발 DB (`DB/`, MySQL 8.4) | ✅ `ssaltamp-mysql` 운영 중 | 마이그레이션 up/down/up + `alembic check` |
| 실기기 테스트 | ✅ 휴대폰 → 카카오 로그인 → 자동 적립 성공 | 2026-12-08 |
| 보안 검토 | ✅ critical/high 0건, 발견 항목 모두 반영 | 별도 리뷰 + PoC 26개 |
| Railway 호스팅 | ✅ https://ssal-tamp.up.railway.app (싱가포르) | 공개 점검: health, SPA, CSRF, 보안 헤더, rate limit, 실제 IP, prod에서 docs·dev 로그인 404, cleanup 크론 1회 실행 |
| API 문서 | ✅ `API.md` + Swagger 설명(dev `/api/docs`) | 모든 API·필드 설명 |

## 완료된 기능

**소비자**
- QR 스캔(`/c/:token`) → 로그인 확인 → 카카오 OAuth → 자동 적립. 재방문은 로그인 없이 즉시 적립(세션 60일 슬라이딩, 최대 180일)
- 홈(`/`): 매장별 스탬프 카드, 쿠폰함, 행사 매장
- 회원 탈퇴(I2 B안): 세션 폐기, 카카오 연결 끊기, 개인정보 tombstone, 스탬프/쿠폰/멤버십 삭제, 재가입 시 새 계정
- 카카오 연결 해제 웹훅 수신(공개 https 필요)

**매장 / 점주**
- 일회용 QR 발급(256bit 토큰, 해시 저장, TTL 5분, 단일 사용, 동시 적립 1회 보장, 매장당 시간당 발급 상한)
- 발급 기록: `?state=auto|manual`, manual은 사유 필수, 발급 주체(기기 키/점주)·발급 시각·적립 시각 기록, `order_ref`(POS 연동용) 자리 확보
- 반복 수동 적립 경고: 발급 기록에 적립 고객의 매장별 익명 번호 표시, 같은 고객이 7일 안에 수동 적립을 3번 이상 받으면 경고
- 수동 발급 켜기/끄기: 점주가 `/admin`에서 매장별로 설정, 끄면 기기와 점주 화면의 수동 발급 모두 거절
- 매장 설정: 점주가 `/admin`에서 매장 이름·목표 개수·재적립 대기 시간 변경, 다른 회원에게 매장 넘기기(점주 변경)
- `/store`: 기기용 QR 발급 화면(자동/수동 선택, 적립 완료 폴링)
- `/admin`: 점주 화면 — 기기 키 발급·폐기, 수동 QR 발급, 발급 기록, 7/30일 통계
- 점주 등록: 운영자 스크립트 `add_owner` (셀프 가입 없음), `staff` 역할은 정의만

**보안**
- CSRF Origin 검사, `__Host-` 쿠키(https), 세션 고정 방지, `next` 오픈 리다이렉트 차단, `APP_ENV` 기본값 prod(fail-closed)
- nginx: CSP·보안 헤더, 경로별 rate limit(429 JSON), 접속 로그 토큰 마스킹, 본문 16KB
- 개발용 로그인: dev + loopback(또는 명시적 opt-in 시 사설 IP)에서만, prod에서는 마운트 안 됨

## 실행 모드

| 모드 | 용도 | 비고 |
|---|---|---|
| dev | PC 로컬 | `http://localhost:8080`, 개발용 로그인 |
| LAN | 같은 Wi-Fi 휴대폰 테스트 | `deploy/lan-ip.ps1 -Write`, 방화벽 8080(Private) 필요, 카카오 LAN IP Redirect URI 동작 확인 |
| tunnel | 외부 https (Cloudflare quick tunnel) | prod 설정으로 동작, 실행마다 주소 변경 → 카카오 Redirect URI 재등록 |
| prod | 실서비스 | TLS, HSTS, 실제 도메인 필요 |
| Railway | 호스팅 (prod 설정) | mysql·was·web·cleanup 4개 서비스, `main` 푸시 시 자동 배포. README "Railway" 참고 |

명령은 README의 각 섹션 참고. 현재 PC에서는 **LAN 모드 + `DB/compose.external-db.yml`** 로 실행 중.

## 사용자 측 남은 설정

- [ ] 카카오 콘솔에 Railway 주소 등록: Redirect URI `https://ssal-tamp.up.railway.app/api/auth/kakao/callback`, 플랫폼 > Web 사이트 도메인 `https://ssal-tamp.up.railway.app`
- [ ] Railway에 점주 등록하려면 SSH 키 1회 등록(`ssh-keygen -t ed25519` → `railway ssh keys add`) 후 `add_owner` 실행 (Railway DB는 비어 있음, 매장 0개)
- [ ] 카카오 콘솔 **동의항목 > 닉네임** 설정 (현재 카카오 가입자의 닉네임이 비어 있음, 설정 후 탈퇴·재로그인해야 반영)
- [ ] `KAKAO_ADMIN_KEY` (탈퇴 시 카카오 연결 끊기, 웹훅 검증) — 없으면 연결 끊기만 건너뜀
- [ ] 웹훅 URL 등록 (공개 https 도메인 확보 후)
- [ ] (선택) 워커 권한 설정 `.claude/settings.json` — 자동 모드 정책상 AI가 직접 만들 수 없어 사용자가 생성해야 함
- [ ] 휴대폰 테스트 후 방화벽 규칙 제거: `Remove-NetFirewallRule -DisplayName "ssal-tamp dev 8080 (LAN)"`

## 알려진 위험 / 보류

- nginx **에러 로그**에는 백엔드 장애 시 요청 줄이 마스킹 없이 남을 수 있음 (접속 로그는 마스킹됨)
- QR 가로채기(카운터 QR을 다른 손님이 먼저 촬영): 짧은 TTL + POS 화면 "적립 완료" 표시로만 대응, `claim_nonce` 미구현
- 기기 키 `auto` 발급은 "기기가 자동이라고 신고한 것" — 결제 보장 auto는 POS API 이후. **수동 발급을 꺼도 `/store`에서 "자동"을 고르면 결제 없이 발급할 수 있음**
- 시간당 발급 상한은 데미지 상한 용도(엄격한 쿼터 아님)
- `add_owner`와 탈퇴가 정확히 동시에 실행되면 tombstone 유저에 멤버십이 남을 수 있음(로그인 불가라 무해, 운영자 스크립트라 실발생 가능성 낮음)
- 카카오 연결 끊기 실패 시 재시도 큐 없음(로그만 남김)
- 쿠폰 삭제(탈퇴)로 통계 `coupons_issued`가 줄어듦(허용)
- Railway: HSTS 미적용(TLS는 Railway 엣지에서 종료), DB 백업은 체험 요금제라 Railway 볼륨 백업이 없고, 변경 전 수동 덤프만 `DB/backup/`(git 제외)에 있음(README "Railway"의 덤프 명령), 기기 키 접두사 `sk_live_`가 Stripe 키 형식과 같아 GitHub 등 비밀값 스캐너에 오탐될 수 있음
- 개인정보 처리방침 페이지 없음(Railway DB가 싱가포르라 국외 이전 안내도 필요) — 실제 고객을 받기 전 필수
- 기기 키로 수동 발급하면 발급자가 기기 이름으로만 남아 어느 점원인지 알 수 없음
- 반복 수동 적립 경고는 탈퇴 후 재가입하거나 여러 계정을 쓰면 피할 수 있음
- was의 DB 연결에 시간 제한(`connect_timeout`)이 없어, DB가 재시작되는 순간 들어온 요청은 연결 시도마다 약 2분씩 기다리다 실패할 수 있음(2026-12-12 DB 재시작 때 확인)

## 다음 후보

1. **POS/키오스크 연동 API** (`POST /api/pos/v1/qr-tokens`, 단말 서명 + `order_ref` UNIQUE, 항상 `state=auto`)
2. 쿠폰 사용 처리 (고객 화면 일회용 코드 → 점원 확인, 역방향)
3. 점주의 직원 초대·권한 관리 (`staff`)
4. 보상·행사 문구 수정
5. 고정 도메인 + prod 배포, 카카오 웹훅 실연동

## 주요 결정 기록

| 날짜 | 결정 |
|---|---|
| 2026-12-07 | PIN 방식 → 일회용 QR 토큰 방식, SPA/API 같은 도메인, 세션은 HttpOnly 쿠키 |
| 2026-12-07 | 적립 1회=1개 고정, 목표 달성 시 쿠폰 발급 후 count 차감, 쿨타임 거절 시 토큰 미소비, 같은 유저 재claim은 멱등 200 |
| 2026-12-08 | 탈퇴 정책 B안(새 계정), 점주 탈퇴 시 멤버십 삭제·기기 키 유지 |
| 2026-12-08 | 점주 = 사람(카카오) + `store_members`, 기기 = 기기 키. 점주 등록은 운영자 승인 |
| 2026-12-08 | 본인 적립은 막지 않고 발급 기록으로 감사. QR 발급에 `state=auto|manual`, manual은 사유 필수 |
| 2026-12-08 | 개발 DB를 `DB/docker-compose.yml`의 `ssaltamp-mysql`(8.4, 127.0.0.1)로 교체, 이전 컨테이너는 `DB/backup/`에 덤프 후 삭제 |
| 2026-12-08 | 미사용 QR 토큰 90일 보관 |
| 2026-12-08 | Railway 호스팅: 싱가포르 리전, DB는 `mysql:8.4` 이미지 + 볼륨(비밀번호는 Railway 생성), was는 비공개·web만 공개 |
| 2026-12-10 | 점주에게는 적립 고객을 닉네임 대신 매장별 익명 번호로만 표시, 7일 내 수동 적립 3번부터 경고(차단은 안 함) |
| 2026-12-11 | 수동 발급 on/off는 매장별, 기본 켜짐, 끄면 점주 본인의 수동 발급도 거절 |
| 2026-12-11 | 자동 발급은 POS 연동을 전제로 한 기능이라 별도 제한 없이 유지 (기기 키별 자동 발급 허용은 만들지 않음) |
| 2026-12-11 | 최초 등록만 운영자 스크립트, 이후 매장 관리는 점주가 직접. 점주 변경은 회원 ID로 즉시 이전. 다음 단계는 owner/staff 기능 |
| 2026-12-12 | Railway mysql: `performance_schema` 끔(메모리 약 515MB → 230MB). 저장된 시작 명령의 `--datadir=/var/lib/mysql/data`가 실제 데이터 위치와 달라 재배포하면 빈 DB가 뜰 상태였음 → `/var/lib/mysql`로 바로잡아 함께 적용 |
