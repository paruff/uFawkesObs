#!/usr/bin/env bash
# Telemetry round-trip smoke: one trace, log and metric through the Collector
# into Tempo, Loki and Prometheus. Uses tests/smoke/smoke_telemetry.py when
# python3 is available; falls back to curl for deploy hosts without python3.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [ "${SMOKE_FORCE_SHELL:-0}" != "1" ] \
  && command -v python3 > /dev/null 2>&1 \
  && [ -f "${REPO_ROOT}/tests/smoke/smoke_telemetry.py" ]; then
  exec python3 "${REPO_ROOT}/tests/smoke/smoke_telemetry.py"
fi

OTLP="${SMOKE_OTLP_URL:-http://localhost:4318}"
TEMPO="${SMOKE_TEMPO_URL:-http://localhost:3200}"
LOKI="${SMOKE_LOKI_URL:-http://localhost:3100}"
PROM="${SMOKE_PROM_URL:-http://localhost:9090}"
TIMEOUT="${SMOKE_TIMEOUT:-60}"
COLLECTOR="${SMOKE_COLLECTOR_CONTAINER:-otel-collector}"
OTLP="${OTLP%/}"
TEMPO="${TEMPO%/}"
LOKI="${LOKI%/}"
PROM="${PROM%/}"
SERVICE="smoke-telemetry"

random_hex() {
  local bytes="$1"
  od -An -N"${bytes}" -tx1 /dev/urandom | tr -d ' \n'
}

run_id="$(random_hex 6)"
trace_id="$(random_hex 16)"
span_id="$(random_hex 8)"
now_s="$(date +%s)"
now_ns="${now_s}000000000"
end_ns="$((now_s + 1))000000000"
start_ns="$((now_s - 300))000000000"
window_end_ns="$((now_s + 300))000000000"

resource="{\"attributes\":[{\"key\":\"service.name\",\"value\":{\"stringValue\":\"${SERVICE}\"}},{\"key\":\"smoke.run_id\",\"value\":{\"stringValue\":\"${run_id}\"}}]}"
attr="[{\"key\":\"run_id\",\"value\":{\"stringValue\":\"${run_id}\"}}]"
traces_payload="{\"resourceSpans\":[{\"resource\":${resource},\"scopeSpans\":[{\"spans\":[{\"traceId\":\"${trace_id}\",\"spanId\":\"${span_id}\",\"name\":\"smoke-span\",\"kind\":1,\"startTimeUnixNano\":\"${now_ns}\",\"endTimeUnixNano\":\"${end_ns}\",\"attributes\":${attr}}]}]}]}"
logs_payload="{\"resourceLogs\":[{\"resource\":${resource},\"scopeLogs\":[{\"logRecords\":[{\"timeUnixNano\":\"${now_ns}\",\"severityText\":\"INFO\",\"body\":{\"stringValue\":\"smoke-telemetry ${run_id}\"},\"attributes\":${attr}}]}]}]}"
metrics_payload="{\"resourceMetrics\":[{\"resource\":${resource},\"scopeMetrics\":[{\"metrics\":[{\"name\":\"smoke_probe\",\"gauge\":{\"dataPoints\":[{\"timeUnixNano\":\"${now_ns}\",\"asDouble\":1.0,\"attributes\":${attr}}]}}]}]}]}"

send_signal() {
  local signal="$1"
  local payload="$2"
  if ! curl -sf --connect-timeout 5 --max-time 10 -X POST \
    -H 'Content-Type: application/json' --data-binary "${payload}" \
    "${OTLP}/v1/${signal}" > /dev/null; then
    echo "FAIL: could not send ${signal} to ${OTLP} (is the stack up?)" >&2
    return 1
  fi
}

send_signal traces "${traces_payload}"
send_signal logs "${logs_payload}"
send_signal metrics "${metrics_payload}"

check_traces() {
  local response
  response="$(curl -sf --max-time 10 -G \
    --data-urlencode "q={ span.run_id = \"${run_id}\" }" \
    "${TEMPO}/api/search" 2> /dev/null)" || return 1
  case "${response}" in
    *"${run_id}"*) return 0 ;;
    *) return 1 ;;
  esac
}

check_logs() {
  local response
  response="$(curl -sf --max-time 10 -G \
    --data-urlencode "query={service_name=\"${SERVICE}\"} |= \"${run_id}\"" \
    --data-urlencode "start=${start_ns}" \
    --data-urlencode "end=${window_end_ns}" \
    "${LOKI}/loki/api/v1/query_range" 2> /dev/null)" || return 1
  case "${response}" in
    *"${run_id}"*) return 0 ;;
    *) return 1 ;;
  esac
}

check_metrics() {
  local response
  response="$(curl -sf --max-time 10 -G \
    --data-urlencode "query={__name__=~\".*smoke_probe.*\",run_id=\"${run_id}\"}" \
    "${PROM}/api/v1/query" 2> /dev/null)" || return 1
  case "${response}" in
    *"${run_id}"*) return 0 ;;
    *) return 1 ;;
  esac
}

traces_ok=0
logs_ok=0
metrics_ok=0
deadline="$((now_s + TIMEOUT))"
while :; do
  if [ "${traces_ok}" -eq 0 ] && check_traces; then
    traces_ok=1
    echo "ok: traces arrived (run ${run_id})"
  fi
  if [ "${logs_ok}" -eq 0 ] && check_logs; then
    logs_ok=1
    echo "ok: logs arrived (run ${run_id})"
  fi
  if [ "${metrics_ok}" -eq 0 ] && check_metrics; then
    metrics_ok=1
    echo "ok: metrics arrived (run ${run_id})"
  fi

  if [ "${traces_ok}" -eq 1 ] && [ "${logs_ok}" -eq 1 ] && [ "${metrics_ok}" -eq 1 ]; then
    echo "PASS: traces, logs and metrics all traversed Collector -> backend"
    exit 0
  fi

  if [ "$(date +%s)" -ge "${deadline}" ]; then
    break
  fi
  sleep 2
done

echo "FAIL: signal(s) never arrived within ${TIMEOUT}s (run ${run_id})" >&2
if [ "${traces_ok}" -eq 0 ]; then echo "  traces" >&2; fi
if [ "${logs_ok}" -eq 0 ]; then echo "  logs" >&2; fi
if [ "${metrics_ok}" -eq 0 ]; then echo "  metrics" >&2; fi
echo "--- collector log tail ---" >&2
if command -v docker > /dev/null 2>&1; then
  docker logs --tail 40 "${COLLECTOR}" 2>&1 || true
fi
exit 1
