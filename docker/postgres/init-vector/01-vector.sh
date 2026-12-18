#!/bin/bash
# Vector store (pgvector in its own PostgreSQL instance): embeddings of document
# chunks and of memory facts. Rebuildable from the main DB at any time.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE DATABASE vectors_test OWNER ${POSTGRES_USER};
SQL
for db in "$POSTGRES_DB" vectors_test; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" -c "CREATE EXTENSION IF NOT EXISTS vector;"
done
