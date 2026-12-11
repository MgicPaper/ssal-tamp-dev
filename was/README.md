# ssal-tamp 백엔드: 서버 스크립트

운영자가 서버에서 직접 실행하는 명령 설명서. 전체 실행·배포 방법은 [`../README.md`](../README.md), API는 [`../API.md`](../API.md)를 본다.

| 스크립트 | 하는 일 | 언제 쓰나 | 운영에서 |
|---|---|---|---|
| [`add_owner`](#add_owner-매장-생성-점주-등록) | 매장 생성, 점주 등록 | 새 업체가 들어올 때 | 사용 |
| [`seed`](#seed-데모-매장-만들기) | 데모 매장 + 기기 키 생성 | 개발·시연 준비 | **쓰지 않음** |
| [`cleanup`](#cleanup-오래된-데이터-정리) | 오래된 QR·세션 삭제 | 매일 자동 실행 | 사용 (자동) |
| [`alembic`](#alembic-db-마이그레이션) | DB 구조 변경 | 모델을 바꿨을 때 | 배포 시 자동 |
| [`serve`](#서버-실행) | API 서버 실행 | Railway 시작 명령 | 사용 (자동) |

## 실행 위치

스크립트는 모두 `DATABASE_URL`이 가리키는 DB에 **바로 반영된다.** 실행 전에 어느 DB인지 확인한다.
아래에서 `<명령>`은 `python -m ssal_tamp.scripts.…` 부분이다.

| 대상 | 실행 방법 |
|---|---|
| 내 PC (`was/.env`의 DB) | `was/` 폴더에서 `uv run <명령>` |
| Docker Compose | 저장소 루트에서 `docker compose <실행 중인 스택과 같은 -f, --env-file> exec was <명령>` |
| Railway (운영) | 저장소 루트에서 `railway ssh --service was -- <명령>` |

같은 명령을 세 곳에서 실행하면 이렇게 된다.

```sh
# 내 PC
cd was
uv run python -m ssal_tamp.scripts.cleanup --dry-run

# Docker Compose (dev)
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml --env-file deploy/.env \
  exec was python -m ssal_tamp.scripts.cleanup --dry-run

# Railway
railway ssh --service was -- python -m ssal_tamp.scripts.cleanup --dry-run
```

처음 한 번 필요한 준비:

- **내 PC:** `was/.env.example`을 `was/.env`로 복사해 채우고 `uv sync`, `uv run alembic upgrade head`
- **Railway:** `railway login`, `railway link`, SSH 키 등록(`ssh-keygen -t ed25519` → `railway ssh keys add`)

옵션은 각 명령에 `--help`를 붙여 볼 수 있다. 종료 코드는 성공 `0`, 대상 없음 등 실행 오류 `1`, 옵션 오류 `2`다.

## `add_owner`: 매장 생성, 점주 등록

매장의 **최초 등록**용이다. 셀프 가입이 없어서 첫 점주는 이 스크립트로만 등록한다. 이후의 이름·목표·쿨타임 변경과 점주 변경은 점주가 `/admin` > **매장 설정**에서 직접 한다.

**먼저 점주의 회원 ID가 필요하다.** 점주가 카카오로 한 번 로그인한 뒤 `/admin`에 표시되는 "내 ID"를 운영자에게 보낸다. 이미 매장이 있으면 같은 화면의 "내 ID 보기"를 펼친다. 대상 서버에서 로그인한 ID여야 한다(PC와 Railway는 DB가 다르다).

```sh
# 새 매장을 만들고 점주로 등록
python -m ssal_tamp.scripts.add_owner --create-store "가게 이름" --goal 10 --cooldown 600 --user <회원 ID>

# 이미 있는 매장에 점주 추가
python -m ssal_tamp.scripts.add_owner --store <매장 public_id> --user <회원 ID>
```

| 옵션 | 필수 | 기본값 | 설명 |
|---|---|---|---|
| `--user` | ✅ | | 점주의 회원 ID |
| `--create-store` | 둘 중 하나 | | 새 매장 이름 (1~100자) |
| `--store` | 둘 중 하나 | | 기존 매장의 `public_id` |
| `--goal` | | 10 | 쿠폰 1장에 필요한 스탬프 수 (1~50). `--create-store` 전용 |
| `--cooldown` | | 600 | 같은 고객이 다시 적립할 수 있을 때까지의 초 (0~604800, 7일). `--create-store` 전용 |

출력 예:

```
Created store '새 가게' (public_id=01a2..., goal=10, cooldown=30s) with owner 01a2...
```

- 여러 번 실행해도 안전하다. 그 점주가 이미 가진 **같은 이름의 매장**이 있으면 새로 만들지 않고 `No change`를 출력한다. 이때 `--goal`, `--cooldown`을 다르게 줘도 **기존 값은 바뀌지 않는다.**
- 한 매장에 점주를 여러 명 둘 수 있다. `staff`로 등록된 사람은 점주로 승격된다.
- 새 매장에는 기기 키가 없다. 점주가 `/admin` > **기기 키**에서 발급한다.
- 점주가 탈퇴해 관리할 사람이 없는 매장은 `--store`로 새 점주를 연결한다.
- 공동 점주 해제와 매장 삭제 기능은 아직 없다.

| 오류 | 원인 |
|---|---|
| `no active user with id …` | ID 오타, 다른 서버에서 로그인한 ID, 또는 탈퇴한 회원 |
| `no store with public_id …` | 매장 ID 오타, 또는 다른 서버의 매장 |

## `seed`: 데모 매장 만들기

행사 문구와 보상까지 채운 데모 매장과 기기 키를 한 번에 만든다. 행사 매장 목록에도 노출되므로 **운영 DB에서는 실행하지 않는다.**

```sh
python -m ssal_tamp.scripts.seed --goal 3 --cooldown-sec 0
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--name` | 데모 카페 | 매장 이름 |
| `--goal` | 10 | 쿠폰 1장에 필요한 스탬프 수 |
| `--cooldown-sec` | 600 | 재적립 대기 시간(초). `add_owner`의 `--cooldown`과 옵션 이름이 다르다 |
| `--owner` | 없음 | 점주로 등록할 회원 ID |

- 기기 키(`sk_live_…`)는 **이때 한 번만** 출력된다. DB에는 해시만 남아 다시 볼 수 없다.
- 실행할 때마다 **새 매장이 생긴다.** 이름이 같아도 재사용하지 않는다.

## `cleanup`: 오래된 데이터 정리

```sh
python -m ssal_tamp.scripts.cleanup --dry-run   # 지울 개수만 확인
python -m ssal_tamp.scripts.cleanup             # 실제 삭제
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--token-days` | 90 | **적립되지 않은** QR을 만료 후 며칠 동안 남길지 |
| `--days` | 7 | 만료되거나 로그아웃된 세션을 며칠 동안 남길지 |
| `--dry-run` | | 삭제하지 않고 개수만 출력 |

- **삭제한 데이터는 되돌릴 수 없다.** 기본값을 바꿀 때는 `--dry-run`을 먼저 실행한다.
- `--token-days`를 줄이면 점주 화면의 발급 기록과 통계(최대 90일)에서도 그만큼 사라진다.
- 적립된 QR, 적립 기록, 스탬프, 쿠폰은 지우지 않는다.
- 서버가 동작 중이어도 실행할 수 있다.
- **자동 실행:** Railway는 `cleanup` 서비스가 매일 04:00(한국 시간)에 실행한다. 직접 운영하는 서버는 cron 등록이 필요하다([`../README.md`](../README.md)의 "Periodic cleanup").

## `alembic`: DB 마이그레이션

`was/` 폴더에서 실행한다. 배포할 때는 Railway의 pre-deploy와 Compose의 `migrate` 서비스가 `upgrade head`를 자동으로 실행한다.

```sh
uv run alembic upgrade head                            # 최신 구조로 적용
uv run alembic current                                 # 현재 적용된 버전
uv run alembic check                                   # 모델과 DB 구조가 같은지 확인
uv run alembic revision --autogenerate -m "변경 내용"  # 새 마이그레이션 생성 (내용을 꼭 검토)
uv run alembic downgrade -1                            # 한 단계 되돌리기
```

`downgrade`는 추가했던 칸과 표를 **데이터까지 지운다.** 운영 DB에서는 백업 없이 실행하지 않는다.

## 서버 실행

| 명령 | 용도 |
|---|---|
| `uv run ssal-tamp` | 로컬 개발. `http://127.0.0.1:8000` |
| `uv run uvicorn ssal_tamp.main:app --reload` | 로컬 개발, 코드 수정 시 자동 재시작 |
| `python -m ssal_tamp.serve` | Railway용. IPv4와 IPv6를 함께 받는다. `PORT`(기본 8000), `FORWARDED_ALLOW_IPS`를 읽는다 |

`APP_ENV=dev`이면 `/api/docs`에서 Swagger 문서를 볼 수 있다.

## 테스트와 코드 검사

```sh
uv run pytest            # 임시 SQLite 사용, 별도 DB 불필요
uv run ruff check .
uv run ruff format .
```
