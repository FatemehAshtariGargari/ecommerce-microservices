#!/bin/sh
# Database-per-service: every service gets its own database and its own login role,
# and no role can touch another service's database.
set -e

create_db() {
  role="$1"; password="$2"; db="$3"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<SQL
CREATE ROLE ${role} LOGIN PASSWORD '${password}';
CREATE DATABASE ${db} OWNER ${role};
REVOKE ALL ON DATABASE ${db} FROM PUBLIC;
GRANT ALL ON DATABASE ${db} TO ${role};
SQL
}

create_db user_svc    "$USER_DB_PASSWORD"    user_db
create_db order_svc   "$ORDER_DB_PASSWORD"   order_db
create_db payment_svc "$PAYMENT_DB_PASSWORD" payment_db
