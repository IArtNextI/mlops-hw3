#!/usr/bin/env bash
# Regenerates every artefact referenced in reports/REPORT.md on the current code.
# Uses the LLM configured in .env (the simulator by default; with a real provider eval and load are paid).
# The quota experiment always runs on the simulator. Requires: make up && make seed.
set -euo pipefail
cd "$(dirname "$0")/.."
D=results/diagnostics
mkdir -p "$D"
tools() { docker compose run --rm -T tools python -m "$@"; }
log() { echo; echo "### $*"; }
LABEL=$(sed -n 's/^LLM_MODEL=//p' .env)   # load runs are named after the model
SIM="LLM_PROVIDER=sim LLM_MODEL=nimbus-sim-1 LLM_BASE_URL=http://llm-sim:8200/v1 LLM_API_KEY="
sim_up() { env $SIM "$@" docker compose up -d --wait llm-sim app; }
sim_load() { env $SIM docker compose run --rm -T tools python -m nimbus_eval.load --config baseline --levels 1,4,8 --label "$1" | tail -1; }

log "seed twice (second run must create nothing)"
{ make seed | tail -n +2; make seed | tail -n +2; } > "$D/seed_twice.txt" 2>&1
make health > "$D/health.txt" 2>&1
log "tests in Docker"
make test 2>&1 | grep -E 'passed|failed|error' | tee "$D/make_test.txt"
log "release check (stage 1) for both configs"
for C in baseline candidate; do docker compose run --rm -T test python -m nimbus_eval.release_check --config $C | tail -2; done
log "retrieval diagnostic (no LLM)"
tools nimbus_eval.retrieval_diag > "$D/retrieval_recall_vector_vs_hybrid.json"
log "evaluation: 2 runs per config"
make eval CONFIG=baseline RUNS=2 | tail -1
make eval CONFIG=candidate RUNS=2 | tail -1
log "load: both configs at 1/4/8"
tools nimbus_eval.load --config baseline --levels 1,4,8 --label "$LABEL" | tail -1
tools nimbus_eval.load --config candidate --levels 1,4,8 --label "$LABEL" | tail -1
log "provider quota simulation (2 concurrent calls): app cap 4, then cap 2"
sim_up SIM_MAX_CONCURRENCY=2
sim_load sim-quota2
sim_up SIM_MAX_CONCURRENCY=2 NIMBUS_MAX_CONCURRENT_LLM=2
sim_load sim-quota2-capped2
docker compose up -d --wait llm-sim app
log "comparison against release/criteria.yaml"
B=$(ls -d results/eval/baseline/*/ | tail -1); C=$(ls -d results/eval/candidate/*/ | tail -1)
L=$(ls -d results/load/candidate/*-"$LABEL"/ | tail -1)
docker compose run --rm -T tools python -m nimbus_eval.compare --baseline "$B" --candidate "$C" --load-summary "$L/summary.json" | tail -4
log "traces, document update, switch + rollback"
make traces | tail -1
make demo-doc-update | tail -1
make demo-switch | tail -1
log "persistence across seed and down/up"
S=$D/persistence.json
{ tools nimbus_eval.persistence_demo before --state $S; make seed | grep -A3 '"domain"'; make down >/dev/null 2>&1; make up | tail -1;
  tools nimbus_eval.persistence_demo after --state $S; } > "$D/persistence_demo.txt" 2>&1
log "real vector-store outage"
{ echo "## stop vectordb"; docker compose stop vectordb; echo "## make health (expect FAIL, exit 1)"; make health || echo "exit=$?";
  echo "## request during outage"
  docker compose run --rm -T tools python -c "
import os,json
from nimbus_eval.client import Client
c=Client('http://app:8000', os.environ['NIMBUS_TOKEN_ALICE'], os.environ['NIMBUS_ADMIN_TOKEN'])
r=c.send(c.new_dialog(), 'Сколько дней хранится корзина на Team?')
st=[e['data'] for e in r['events'] if e['type']=='status' and e['data'].get('stage')=='retrieval_done']
print(json.dumps({'status':r['status'],'retrieval_done':st,'sources':r['done']['sources'],'duration_ms':round(r['duration_ms'])},ensure_ascii=False))"
  echo "## start vectordb"; docker compose start vectordb; sleep 5; make health; } > "$D/vectordb_outage.txt" 2>&1
echo "done"
