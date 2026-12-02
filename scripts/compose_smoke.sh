#!/usr/bin/env bash
# End-to-end smoke test of the Docker Compose deployment (API + Qdrant server).
#
#   docker compose up -d --build --wait
#   scripts/compose_smoke.sh
#
# Creates a temporary collection, ingests two sample documents with the real embedding model
# (downloaded into the rag-models volume on first use), retrieves, checks consistency and deletes
# the collection again. JSON is parsed with the API container's Python, so the host needs only
# bash, curl and docker.
set -euo pipefail

API="${API:-http://127.0.0.1:8000/api/v1}"
COLLECTION="smoke-$(date +%s)"
cd "$(dirname "$0")/.."

step() { printf '\n== %s\n' "$*"; }
fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}
# MSYS_NO_PATHCONV: Git Bash on Windows must not rewrite paths meant for the container.
in_api() { MSYS_NO_PATHCONV=1 docker compose exec -T api "$@"; }
# json 'expression over d' < body: evaluates a Python expression with the parsed body as `d`.
json() { in_api python -c "import json, sys; d = json.load(sys.stdin); print($1)"; }
expect_status() {
  local expected=$1 actual=$2 what=$3
  [ "$actual" = "$expected" ] || fail "$what: HTTP $actual, expected $expected"
}

step "container runs unprivileged and its volumes are writable"
in_api sh -c 'test "$(id -u)" != 0 && test -w /data && test -w /models' ||
  fail "the API must run as non-root with writable /data and /models"

step "Qdrant does not report telemetry"
# Output is captured before grep: `producer | grep -q` under pipefail fails at random, because
# grep exits at the first match and the producer then dies of SIGPIPE.
qdrant_logs=$(docker compose logs qdrant)
grep -q "Telemetry reporting disabled" <<<"$qdrant_logs" ||
  fail "Qdrant telemetry is not disabled"

step "health and readiness"
expect_status 200 "$(curl -s -o /dev/null -w '%{http_code}' "$API/health")" "health"
ready=$(curl -s "$API/health/ready")
[ "$(json 'd["status"]' <<<"$ready")" = ready ] || fail "not ready: $ready"

step "web console is served"
BASE="${API%/api/v1}"
expect_status 200 "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/ui/")" "web console"
page=$(curl -s "$BASE/ui/")
grep -q '<div id="root">' <<<"$page" || fail "/ui/ is not the built console page"
headers=$(curl -sI "$BASE/ui/")
grep -qi "content-security-policy" <<<"$headers" || fail "/ui/ has no CSP header"

step "create collection $COLLECTION"
trap 'curl -s -o /dev/null -X DELETE "$API/collections/$COLLECTION" || true' EXIT
status=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API/collections" \
  -H 'Content-Type: application/json' -d "{\"name\": \"$COLLECTION\"}")
expect_status 201 "$status" "create collection"

step "ingest two documents"
report=$(curl -s -X POST "$API/ingestion?wait=true" -F "collection=$COLLECTION" \
  -F 'metadata={"team": "platform"}' \
  -F files=@examples/sample-docs/networking.md -F files=@examples/sample-docs/http-methods.csv)
json '"\n".join(" ".join(str(i[k] or "") for k in ("source", "status", "error")) for i in d["items"])' <<<"$report"
[ "$(json 'all(i["status"] == "indexed" for i in d["items"])' <<<"$report")" = True ] ||
  fail "not every document was indexed"

step "hybrid retrieval with a metadata filter"
hits=$(curl -s -X POST "$API/retrieval" -H 'Content-Type: application/json' \
  -d "{\"query\": \"Is PUT idempotent?\", \"collection\": \"$COLLECTION\", \"top_k\": 3,
       \"mode\": \"hybrid\", \"filters\": {\"team\": \"platform\"}}")
json '[s["name"] for s in d["trace"]["stages"]], d["trace"]["warnings"]' <<<"$hits"
[ "$(json '"PUT" in d["hits"][0]["chunk"]["text"]' <<<"$hits")" = True ] ||
  fail "the top hit does not mention PUT"
[ "$(json 'd["trace"]["warnings"] == []' <<<"$hits")" = True ] || fail "retrieval warnings"
filtered=$(curl -s -X POST "$API/retrieval" -H 'Content-Type: application/json' \
  -d "{\"query\": \"PUT\", \"collection\": \"$COLLECTION\", \"filters\": {\"team\": \"other\"}}")
[ "$(json 'len(d["hits"])' <<<"$filtered")" = 0 ] || fail "metadata filter did not exclude"

step "metadata and vectors agree (CLI inside the container)"
verify=$(in_api rag-engine collections verify "$COLLECTION")
[ "$(json 'd["consistent"] and d["chunks"] > 0' <<<"$verify")" = True ] ||
  fail "inconsistent collection: $verify"

step "delete the collection"
status=$(curl -s -o /dev/null -w '%{http_code}' -X DELETE "$API/collections/$COLLECTION")
case "$status" in 200 | 204) ;; *) fail "delete collection: HTTP $status" ;; esac
trap - EXIT

printf '\nCompose smoke test passed.\n'
