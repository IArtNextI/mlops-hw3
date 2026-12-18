# Trace viewer: Arize Phoenix (OpenTelemetry/OpenInference, LLM-oriented UI).
# Equivalent to the official arizephoenix/phoenix image, built from the pinned PyPI release.
ARG PYTHON_IMAGE=python:3.12.8-slim-bookworm
FROM ${PYTHON_IMAGE}
ENV PATH=/opt/venv/bin:$PATH PIP_DISABLE_PIP_VERSION_CHECK=1
COPY docker/certs/ /tmp/certs/
COPY docker/phoenix-requirements.lock /tmp/phoenix-requirements.lock
RUN set -eux; \
    cert=""; \
    if ls /tmp/certs/*.crt >/dev/null 2>&1; then cat /tmp/certs/*.crt > /tmp/extra-ca.pem; cert="--cert /tmp/extra-ca.pem"; fi; \
    python3 -m venv /opt/venv; \
    /opt/venv/bin/pip install --no-cache-dir $cert -r /tmp/phoenix-requirements.lock; \
    rm -rf /tmp/certs /tmp/extra-ca.pem /tmp/phoenix-requirements.lock
ENV PHOENIX_WORKING_DIR=/data \
    PHOENIX_TELEMETRY_ENABLED=false \
    PHOENIX_PORT=6006 \
    PHOENIX_HOST=0.0.0.0 \
    PHOENIX_ENABLE_AUTH=false
# Auth is off for this local bench: Phoenix 23 enables it by default and would reject
# unauthenticated OTLP exports (401). The port is published on 127.0.0.1 only (docker-compose.yml).
EXPOSE 6006
CMD ["phoenix", "serve"]
