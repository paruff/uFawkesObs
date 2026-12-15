# Plan: Fail the pipeline gate on non-success, pin the deploy host key, make DORA ingest idempotent

Two independent correctness problems, found by the repository audit and fixed
together because both sit on the path from a merge to a trustworthy DORA
number.

## What changes

**The pre-merge gate.** `pipeline-complete` compared each stage against the
literal `failure`, so a cancelled or timed-out stage printed "Pipeline PASSED"
and the required check went green. It now passes only on `success`. The
`build` stage it used to require duplicated `ci-quality.yml`'s required
`Validate Configs` and `Supply Chain` jobs with its coverage gate disabled, so
it is gone; `ci.yml`'s push-only "Pre-commit Hooks (All Files)" job goes with
it, since `ci-pipeline.yml`'s Pre-flight already runs every file on push plus
the pre-push hook stage. The `pull_request` job that reports the required
"Pre-commit Hooks" check stays.

**SSH host-key pinning.** `deploy.yml` and `cfr-rollback.yml` fell back to
`ssh-keyscan` when `DEPLOY_HOST_KEY` was unset. That accepted whatever key
answered, so an on-path attacker on the first run received `DEPLOY_KEY`. Both
workflows now fail before SSH instead, and `docs/gitops-reconciliation.md`
documents the secret as required.

**Event replay.** The worker wrote `raw_events` and marked the queue row done
as two commits. A restart between them left the row `processing`; `get_pool()`
resets that to `pending`, and the event was written a second time —
double-counting the deployment in Deployment Frequency, Lead Time and CFR.
`record_processed_event()` does both writes in one transaction and skips an
`event_queue_id` that is already recorded, so a replay left over from an
earlier crash cannot duplicate a row either.

**Retry dedupe.** `deployed_at` was part of the idempotency key, but senders
stamp it at send time (`send-dora-deployment-event.sh` runs `date -u` per
invocation), so every retried deploy job hashed differently and the dedupe
never fired for its only client.

**Dead compute paths.** The unused metrics-push helper and its CLI flag, the
`dora_snapshots` table and `write_snapshot`, and the compute image's
`Dockerfile`, `run.sh` and requirements files are removed: Prometheus scrapes
`dora-api` `/metrics` directly and nothing read the snapshots table. The duplicated SQLite DSN
parser and the quadratic rework-rate match go with them.

Follow-up findings from the same audit (scripts, compose port bindings,
pre-commit tree) are listed as follow-ups on the PR and are not in this change.

## Verification Strategy

- `pytest tests/unit/` — every unit test passes, including the new ones that
  fail without these changes:
  - `tests/unit/test_ci_pipeline_gate.py` asserts the gate passes only on
    `success`, that the `build` stage stays removed, and that the
    `pull_request` job still reports the required check name.
  - `tests/unit/test_deploy_pipeline.py::TestSSHPinnedHostKey` asserts no
    `ssh-keyscan` invocation remains in either workflow and that every SSH job
    fails when `DEPLOY_HOST_KEY` is unset.
  - `tests/unit/test_dora_queue_sqlite.py` asserts a second
    `record_processed_event()` for one queue row leaves one `raw_events` row.
  - `tests/unit/test_dora_validator.py` asserts two sends that differ only in
    `deployed_at` hash the same.
- `pre-commit run --all-files` — ruff, mypy, actionlint, gitleaks, yamllint and
  the shift-left parity check pass on this branch.
- `actionlint` validates the edited workflows; `make lint-config` (Docker only,
  no stack needed) validates the Prometheus/OTel/Tempo/Loki/Alloy configs that
  the removed compute files never fed.
- The replay and dedupe behaviour is verified by the unit tests above against
  an in-memory SQLite database, not against a live stack. A live confirmation
  would need one container restart mid-processing and one re-sent deploy
  event; the tests cover the same code path without needing the stack.

## Risk

- A cancelled or skipped stage now blocks merge. Every stage in
  `ci-pipeline.yml` is unconditional, so this cannot fire today; a future
  `if:` on a stage will need the gate updated.
- Removing the `ssh-keyscan` fallback breaks any environment where
  `DEPLOY_HOST_KEY` is unset. It must be set before this merges — deliberate,
  because the fallback was the vulnerability.
- `deployed_at` leaving the hash widens dedupe: two genuinely distinct deploys
  of the same commit, environment, service and status collapse into one. That
  is the intended meaning of a retry, but back-to-back redeploys of an
  unchanged commit are no longer counted twice.

Refs PR #788.
