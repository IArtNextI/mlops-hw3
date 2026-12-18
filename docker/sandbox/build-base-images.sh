#!/usr/bin/env bash
# Builds local substitutes for Docker Hub base images. Only needed where Docker
# Hub is unreachable but Ubuntu package mirrors are (e.g. a locked-down sandbox).
# A normal environment does NOT need this: docker-compose.yml uses pinned public images.
#
#   sudo docker/sandbox/build-base-images.sh
#
# Produces:
#   nimbus-sandbox/ubuntu-python:noble-3.12   (Ubuntu 24.04 + Python 3.12.3 + venv)
#   nimbus-sandbox/pgvector:pg16              (PostgreSQL 16 + pgvector 0.6.0)
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOTFS="${ROOTFS:-/tmp/nimbus-sandbox-rootfs}"

if ! docker image inspect nimbus-sandbox/ubuntu-python:noble-3.12 >/dev/null 2>&1; then
  command -v debootstrap >/dev/null || apt-get install -y debootstrap
  [ -d "$ROOTFS" ] || debootstrap --variant=minbase --components=main,universe \
      --include=ca-certificates,python3,python3-venv,python3-pip,curl,tzdata \
      noble "$ROOTFS" http://archive.ubuntu.com/ubuntu
  cat > "$ROOTFS/etc/apt/sources.list" <<'EOF'
deb http://archive.ubuntu.com/ubuntu noble main universe
deb http://archive.ubuntu.com/ubuntu noble-updates main universe
deb http://security.ubuntu.com/ubuntu noble-security main universe
EOF
  tar -C "$ROOTFS" -c . | docker import \
      -c 'ENV LANG=C.UTF-8 PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' \
      -c 'CMD ["/bin/bash"]' - nimbus-sandbox/ubuntu-python:noble-3.12
fi

docker build --network host -f docker/sandbox/pgvector.Dockerfile -t nimbus-sandbox/pgvector:pg16 .
echo "sandbox base images ready"
