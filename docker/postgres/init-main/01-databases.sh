#!/bin/bash
# Main PostgreSQL: agent application DB (POSTGRES_DB=nimbus, owned by role `app`), a separate
# database + role for the domain HTTP service, and test databases (superuser only).
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
-- the app uses a non-superuser role that owns only its own database
CREATE ROLE app LOGIN PASSWORD '${APP_DB_PASSWORD}';
ALTER DATABASE ${POSTGRES_DB} OWNER TO app;
CREATE ROLE domain LOGIN PASSWORD '${DOMAIN_DB_PASSWORD}';
CREATE DATABASE domain OWNER domain;
-- each role can connect only to its own database
REVOKE CONNECT ON DATABASE ${POSTGRES_DB} FROM PUBLIC;
GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO app;
REVOKE CONNECT ON DATABASE domain FROM PUBLIC;
GRANT CONNECT ON DATABASE domain TO domain;
CREATE DATABASE nimbus_test OWNER ${POSTGRES_USER};
CREATE DATABASE domain_test OWNER ${POSTGRES_USER};
SQL
