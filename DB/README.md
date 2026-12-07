# DB

Database configuration for ssal-tamp.

## Local development: the existing `ssaltamp-sql` container

| item | value |
|---|---|
| container | `ssaltamp-sql` (image `mysql:8.0`, standalone, not managed by compose) |
| host port | `3306` |
| app database | `ssaltamp` (created by `init/01-create-ssaltamp.sql`) |
| app user | `stamp_user` (password is in the container env; copy it into `deploy/.env` as `EXT_DB_PASSWORD`) |
| legacy database | `stamp_db`: an older prototype `users` table (email/pw_hash). Left untouched. |

One-time setup (already done on this machine):

```sh
docker start ssaltamp-sql
docker exec -i ssaltamp-sql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD"' < DB/init/01-create-ssaltamp.sql
```

Then add to `deploy/.env` (gitignored):

```
EXT_DB_USER=stamp_user
EXT_DB_PASSWORD=<stamp_user password>
EXT_DB_NAME=ssaltamp
```

Run the stack against this container (the bundled `mysql` service is not started):

```sh
docker start ssaltamp-sql
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml \
  -f DB/compose.external-db.yml --env-file deploy/.env up -d --build
```

`migrate` runs `alembic upgrade head` against `ssaltamp` on every `up`.

To run the backend on the host instead (`uv run` in `was/`):

```
DATABASE_URL=mysql+aiomysql://stamp_user:<password>@127.0.0.1:3306/ssaltamp?charset=utf8mb4
```

## Notes

- `ssaltamp-sql` publishes 3306 on **all interfaces** (`0.0.0.0`), so it is reachable from the
  LAN. For local-only access, recreate it with `-p 127.0.0.1:3306:3306`, reusing its data volume.
- Its data lives in an anonymous volume. Give it a named volume before relying on it long-term.
- Production uses the bundled `mysql` service in `deploy/docker-compose.yml` (or a managed DB),
  not this container.
