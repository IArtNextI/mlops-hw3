#!/usr/bin/env bash
# Switch baseline -> candidate -> baseline (rollback) with controlled restarts,
# continuing ONE dialog across the switches. Output: results/release/switch_demo_<ts>.json
set -euo pipefail
cd "$(dirname "$0")/.."
STATE="results/release/switch_demo_$(date -u +%Y%m%dT%H%M%SZ).json"
run() { docker compose run --rm -T tools python -m nimbus_eval.switch_demo "$@"; }

make switch CONFIG=baseline
run step --state "$STATE" --text "Сколько дней хранится корзина на Team?"
make switch CONFIG=candidate
run step --state "$STATE" --text "Поддерживает ли наша текущая подписка SAML SSO?"
make switch CONFIG=baseline   # rollback
run step --state "$STATE" --text "Сколько версий файла хранит Team?"
run report --state "$STATE"
echo "saved $STATE"
