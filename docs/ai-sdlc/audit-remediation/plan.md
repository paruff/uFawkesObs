# Plan: Remediate ponytail audit findings

Verified 20 repository findings across deploy/rollback workflow, DORA
ingestion and compute, telemetry configuration, dashboards, scripts and test
dependencies. All were reproduced before fixing.

## What changes

- Deploy and rollback recreate containers (`--force-recreate`); rollback
  triggers on failure of any deploy stage; promotion preserves
  `deploy-previous-good`; CFR rollback targets it.
- DORA idempotency includes `pipeline_url`; FDRT recovery is paired per
  `(source, service)`; compute reads `proxy_metrics`; worker survives
  `mark_failed` errors; failed deployment events are replayed.
- OTel default metrics pipeline excludes AI metrics; AI recording rules no
  longer mask absence with `or vector(0)`.
- Integration isolation strips fixed network names; health checks require
  HTTP 200 and include Tempo; `wait-healthy.sh` rechecks ready services.
- Secret detection is Bash 3.2 compatible, redacts snippets, and its output
  is gitignored; pipefail `grep -q` races are removed.
- Deploy/acceptance workflows no longer cancel in-progress runs. Deploy and
  rollback smoke checks call `scripts/smoke-telemetry.sh`, which uses
  `tests/smoke/smoke_telemetry.py` when `python3` exists and otherwise falls
  back to curl so verification does not silently skip.
- DORA dashboard removes the duplicate panel and labels Deployment Frequency
  per week.
- Dead `tests/e2e`, unused requirements, and unused test dependencies are
  removed; unit requirements include `pytest-bdd` for the acceptance workload
  test import.

## Verification Strategy

- `pytest tests/unit/` passes from a clean venv installed from the committed
  unit lock.
- `pytest tests/integration/` passes against the local Docker daemon.
- Acceptance smoke and full suites pass on a live `core + apps + dora` stack,
  plus `make smoke-telemetry` and the OTel pipeline acceptance script.
- `make lint-config`, `pre-commit run --all-files`, Bash 3.2
  `scripts/test-check-secret-detection.sh`, and
  `bash scripts/check-artifact-chain.sh origin/main HEAD` pass.
- `scripts/smoke-telemetry.sh` passes in both Python and `SMOKE_FORCE_SHELL=1`
  curl-fallback modes against the live stack; fallback is covered by unit tests.
- Live collector check confirms an AI token metric is exported once with
  `ai_*` attributes while normal metrics still flow.

Refs: PR #805.
