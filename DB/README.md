# DB

Local development MySQL for ssal-tamp, kept separate from the app stack so app rebuilds
never touch the data.

| item | value |
|---|---|
| compose file | `DB/docker-compose.yml` (project `ssaltamp-db`) |
| container | `ssaltamp-mysql`, image `mysql:8.4` (LTS) |
| host port | `127.0.0.1:3306` (this PC only) |
| data volume | `ssaltamp-mysql-data` (named; survives `down`, removed only by `down -v`) |
| app database / user | `ssaltamp` / `ssaltamp_app` (privileges on `ssaltamp` only) |
| server config | `command:` flags in `DB/docker-compose.yml` (utf8mb4, UTC, InnoDB, REPEATABLE-READ). Not a mounted my.cnf: Windows bind mounts look world-writable and mysqld ignores them. |
| secrets | `DB/.env` (gitignored), from `DB/.env.example` |

## First start

```sh
cp DB/.env.example DB/.env     # set MYSQL_ROOT_PASSWORD and MYSQL_APP_PASSWORD (URL-safe)
docker compose -f DB/docker-compose.yml --env-file DB/.env up -d
```

The database and app user are created on the first start of an empty volume.

## Run the app stack against it

```sh
docker compose -f deploy/docker-compose.yml -f deploy/compose.dev.yml \
  -f DB/compose.external-db.yml --env-file deploy/.env --env-file DB/.env up -d --build
```

For phone testing add `-f deploy/compose.lan.yml` after `compose.dev.yml` (see the root README).
`migrate` runs `alembic upgrade head` on every `up`.

Backend on the host instead (`uv run` in `was/`):

```
DATABASE_URL=mysql+aiomysql://ssaltamp_app:<password>@127.0.0.1:3306/ssaltamp?charset=utf8mb4
```

## Backups

`DB/backup/` is gitignored. `ssaltamp-sql_20261208-*.sql` there is the dump of the old
`ssaltamp-sql` container (MySQL 8.0) taken before it was deleted: the legacy `stamp_db`
prototype `users` table and an earlier `ssaltamp` test schema.

```sh
# dump
docker exec ssaltamp-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --databases ssaltamp' > DB/backup/ssaltamp_$(date +%Y%m%d).sql
# restore
docker exec -i ssaltamp-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD"' < DB/backup/<file>.sql
```

Production uses the bundled `mysql` service in `deploy/docker-compose.yml` or a managed DB,
not this container.
