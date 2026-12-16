#!/usr/bin/env bash
# ============================================================================
# send-dora-deployment-event.sh — emit a real deployment event to dora-api
# ----------------------------------------------------------------------------
# Called by deploy.yml on the deploy target host (where dora-api is
# co-located per compose.yaml), once per deploy/rollback outcome. This is
# the fix for #267: deploy.yml never sent any deployment event, so
# Deployment Frequency, Lead Time, and FDRT recording rules had nothing to
# compute from.
#
# Best-effort: a failure here must never fail a deploy. Observability is
# not a delivery dependency.
#
# Required env: DORA_REPO, DORA_SERVICE, DORA_ENVIRONMENT, DORA_COMMIT_SHA,
#               DORA_STATUS, DORA_PIPELINE_URL
# Optional env: DORA_PR_MERGED_AT, DORA_INGESTION_URL (default localhost:8088),
#               DORA_API_KEY (sent as a Bearer token if set — #283: this
#               script was the one DORA collector that didn't support it,
#               so setting DORA_API_KEY on dora-api would have silently
#               and permanently stopped deploy-triggered events with only
#               a GitHub Actions warning as evidence)
# ============================================================================

set -euo pipefail

: "${DORA_REPO:?DORA_REPO is required}"
: "${DORA_SERVICE:?DORA_SERVICE is required}"
: "${DORA_ENVIRONMENT:?DORA_ENVIRONMENT is required}"
: "${DORA_COMMIT_SHA:?DORA_COMMIT_SHA is required}"
: "${DORA_STATUS:?DORA_STATUS is required}"
: "${DORA_PIPELINE_URL:?DORA_PIPELINE_URL is required}"

DORA_URL="${DORA_INGESTION_URL:-http://localhost:8088}"
FAILED_QUEUE="${DORA_FAILED_EVENTS_PATH:-${HOME}/.dora-failed-events.jsonl}"
DEPLOYED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)

PR_MERGED_AT_FIELD=""
if [ -n "${DORA_PR_MERGED_AT:-}" ]; then
  PR_MERGED_AT_FIELD=",
  \"pr_merged_at\": \"${DORA_PR_MERGED_AT}\""
fi

PAYLOAD=$(
  cat << EOF
{
  "schema_version": "1.0",
  "event_type": "deployment",
  "repo": "${DORA_REPO}",
  "service": "${DORA_SERVICE}",
  "environment": "${DORA_ENVIRONMENT}",
  "commit_sha": "${DORA_COMMIT_SHA}",
  "deployed_at": "${DEPLOYED_AT}",
  "status": "${DORA_STATUS}",
  "pipeline_url": "${DORA_PIPELINE_URL}"${PR_MERGED_AT_FIELD}
}
EOF
)

send_event() {
  local payload="$1"
  if [ -n "${DORA_API_KEY:-}" ]; then
    curl -sf -X POST "${DORA_URL}/event" \
      -H "Content-Type: application/json" \
      -H "Authorization: Bearer ${DORA_API_KEY}" \
      --connect-timeout 5 --max-time 10 \
      -d "${payload}" > /dev/null
  else
    curl -sf -X POST "${DORA_URL}/event" \
      -H "Content-Type: application/json" \
      --connect-timeout 5 --max-time 10 \
      -d "${payload}" > /dev/null
  fi
}

# Drain events saved while dora-api was unreachable. Successful lines are
# dropped, failures are kept in the queue for the next invocation.
replay_failed_events() {
  [ -s "${FAILED_QUEUE}" ] || return 0
  local tmp line
  tmp="${FAILED_QUEUE}.tmp.$$"
  : > "${tmp}"
  while IFS= read -r line || [ -n "${line}" ]; do
    [ -n "${line}" ] || continue
    if send_event "${line}"; then
      echo "[dora] replayed queued deployment event"
    else
      printf '%s\n' "${line}" >> "${tmp}"
    fi
  done < "${FAILED_QUEUE}"
  mv "${tmp}" "${FAILED_QUEUE}"
}

replay_failed_events || true

if send_event "${PAYLOAD}"; then
  echo "[dora] deployment event sent (status=${DORA_STATUS})"
else
  # #324: previously just warned and discarded the payload — a lost
  # rollback event unpairs recovery time from its failure event, silently
  # skewing CFR/FDRT with no way to backfill. Persist to a local queue
  # instead so it's recoverable, without making a DORA hiccup fail the
  # deploy (still best-effort, per this script's own contract above).
  if printf '%s\n' "${PAYLOAD}" | tr -d '\n' >> "${FAILED_QUEUE}" 2> /dev/null \
    && printf '\n' >> "${FAILED_QUEUE}" 2> /dev/null; then
    echo "::warning::Failed to send DORA deployment event — queued to ${FAILED_QUEUE} for retry (non-fatal, #324)"
  else
    echo "::warning::Failed to send DORA deployment event AND failed to queue it to ${FAILED_QUEUE} — event is lost (non-fatal)"
  fi
fi
