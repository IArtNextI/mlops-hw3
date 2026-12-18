# One image for the agent API, the domain service, the LLM simulator, tests and eval.
# PYTHON_IMAGE is pinned; it can be overridden for offline/sandboxed builds
# (see docker-compose.sandbox.yml), the Python version stays 3.12.
ARG PYTHON_IMAGE=python:3.12.8-slim-bookworm
FROM ${PYTHON_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app

# Optional extra CA certificates (only needed behind a TLS-intercepting proxy).
COPY docker/certs/ /tmp/certs/
COPY requirements.txt requirements.lock /app/
RUN set -eux; \
    cert=""; \
    if ls /tmp/certs/*.crt >/dev/null 2>&1; then cat /tmp/certs/*.crt > /tmp/extra-ca.pem; cert="--cert /tmp/extra-ca.pem"; fi; \
    python3 -m venv /opt/venv; \
    /opt/venv/bin/pip install --no-cache-dir $cert -r /app/requirements.lock; \
    rm -rf /tmp/certs /tmp/extra-ca.pem

COPY . /app

ARG GIT_COMMIT=unknown
ENV NIMBUS_GIT_COMMIT=${GIT_COMMIT}

RUN useradd --create-home --uid 10001 nimbus && mkdir -p /app/results && chown -R nimbus /app/results
USER nimbus

EXPOSE 8000
CMD ["uvicorn", "nimbus.api:app", "--host", "0.0.0.0", "--port", "8000"]
