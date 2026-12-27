#!/usr/bin/env bash
# End-to-end check of the Docker Compose stack: API + worker sharing one SQLite volume.
# Creates an order over HTTP and waits for the separate worker container to deliver it.
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT=outbox-smoke
PY=$(command -v python3 >/dev/null && python3 -c "" 2>/dev/null && echo python3 || echo python)
trap 'docker compose -p "$PROJECT" down -v >/dev/null 2>&1 || true' EXIT

docker compose -p "$PROJECT" up --build -d --wait
curl -fsS http://127.0.0.1:8000/health; echo

KEY="smoke-$(date +%s)"
ORDER=$(curl -fsS -X POST http://127.0.0.1:8000/orders \
  -H 'Content-Type: application/json' -H "Idempotency-Key: $KEY" -d '{"amount_cents":1250}')
echo "created: $ORDER"
ORDER_ID=$(echo "$ORDER" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["order_id"])')

# Same key again must return the same order without creating a second event.
REPEAT=$(curl -fsS -X POST http://127.0.0.1:8000/orders \
  -H 'Content-Type: application/json' -H "Idempotency-Key: $KEY" -d '{"amount_cents":1250}')
echo "repeat:  $REPEAT"

for _ in $(seq 1 30); do
  STATUS=$(curl -fsS "http://127.0.0.1:8000/orders/$ORDER_ID" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["status"])')
  [ "$STATUS" = "delivered" ] && break
  sleep 1
done
echo "final status: $STATUS"
curl -fsS http://127.0.0.1:8000/stats; echo
docker compose -p "$PROJECT" logs --no-color worker | tail -n 5
[ "$STATUS" = "delivered" ] || { echo "FAIL: worker did not deliver the event"; exit 1; }
STATS=$(curl -fsS http://127.0.0.1:8000/stats)
echo "$STATS" | "$PY" -c 'import json,sys; s=json.load(sys.stdin); assert s["orders"]==1 and s["deliveries"]==1, s'
echo "PASS: compose stack delivered exactly one simulated downstream effect for one idempotent order"
