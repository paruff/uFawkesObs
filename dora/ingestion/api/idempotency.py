"""Shared idempotency-key computation for event_queue writes.

Used by queue_sqlite.py so a retried submission hashes identically — the
whole point is that a client retry (same payload, resent after a timeout)
dedupes instead of double-counting DORA metrics.
"""

import hashlib
import json

_DEPLOYMENT_KEY = (
    "event_type",
    "repo",
    "service",
    "environment",
    "commit_sha",
    "status",
    "pipeline_url",
)


def payload_hash(payload: dict) -> str:
    """Return a stable SHA-256 hex digest of a validated event payload.

    Uses a canonical JSON encoding (sorted keys, no whitespace) so the same
    logical payload always hashes the same way regardless of field order.

    ``deployed_at`` is deliberately excluded: senders stamp it at send time
    (scripts/send-dora-deployment-event.sh runs ``date -u`` per invocation),
    so a retried deploy job always produced a new hash and the dedupe never
    fired for the one client this exists for (AF-02). Optional fields such as
    first_commit_at/pr_merged_at stay out for the same reason. ``pipeline_url``
    is included: it identifies the deployment run, so a retry of the same run
    still dedupes while a separate run for the same commit does not.
    """
    if payload.get("event_type") == "deployment":
        payload = {k: payload.get(k) for k in _DEPLOYMENT_KEY}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
