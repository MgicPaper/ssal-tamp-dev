-- ssal-tamp application schema inside the existing `ssaltamp-sql` container.
-- `stamp_db` holds an older prototype `users` table (email/pw_hash) and is left untouched.
-- Run as root:
--   docker exec -i ssaltamp-sql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD"' < DB/init/01-create-ssaltamp.sql
CREATE DATABASE IF NOT EXISTS ssaltamp
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
GRANT ALL PRIVILEGES ON ssaltamp.* TO 'stamp_user'@'%';
FLUSH PRIVILEGES;
