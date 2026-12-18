# OFFLINE SUBSTITUTE for pgvector/pgvector:0.8.0-pg16, used only where Docker Hub
# is unreachable (the sandbox this project was developed in). PostgreSQL 16 +
# pgvector from Ubuntu 24.04 packages, with an entrypoint compatible with the
# official image (POSTGRES_USER/PASSWORD/DB, /docker-entrypoint-initdb.d).
ARG BASE_IMAGE=nimbus-sandbox/ubuntu-python:noble-3.12
FROM ${BASE_IMAGE}
RUN set -eux; apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postgresql-16 postgresql-16-pgvector; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir -p /docker-entrypoint-initdb.d /var/lib/postgresql/data /var/run/postgresql; \
    chown -R postgres:postgres /var/lib/postgresql /var/run/postgresql
ENV PATH=/usr/lib/postgresql/16/bin:$PATH PGDATA=/var/lib/postgresql/data
COPY docker/sandbox/pg-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh
EXPOSE 5432
STOPSIGNAL SIGINT
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["postgres"]
