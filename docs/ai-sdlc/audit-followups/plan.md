# Plan: Resolve the remaining repository-audit findings

Second PR from the ponytail-audit pass (the first, #788, covered the CI gate,
the deploy host key, DORA ingest and the dead DORA code paths). Each finding
below was re-checked against the code before changing anything; six were
already fixed by #788 and are not repeated here.

## What changes

| # | Finding | Resolution |
|---|---------|------------|
| 1 | `scripts/shift-left.sh` parses `.pre-commit-config.yaml` with `python3` + PyYAML, a dependency nothing declares | the pin is read with `awk`; PyYAML is no longer needed and the install line that declared it is gone |
| 2 | `wait-healthy.sh` hardcoded `localhost:3000`, so `GRAFANA_PORT` broke every deploy and rollback | host URL uses `${GRAFANA_PORT:-3000}`, and the script reads `GRAFANA_PORT` from `.env` like compose does |
| 5 | `doctor-stack.sh` guessed the compose project from the checkout directory name, so a clone in another path reported its own containers as a port conflict | reads `.name` from the same compose config it already evaluates |
| 6 | OTLP 4317/4318 published on every interface while the collector accepts unauthenticated OTLP | bind `127.0.0.1` by default via `OTLP_BIND_ADDRESS`; docs and `.env.example` updated |
| 12 | The telemetry generator hardcoded `otel-collector:4317`, ignoring the OTLP env compose sets | reads `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_SERVICE_NAME`; derives `insecure` from the scheme |
| 13 | Two unused `_start_time` locals in the generator | deleted (the request duration is already measured by the instrumentor) |
| 15 | Ten pre-commit hooks can never match a file here (Go, Terraform, Kubernetes, Kustomize, ArgoCD, Helm; `infra/`, `platform/`, `*.tf`, `*.go` and `scripts/render-all-applications.sh` do not exist) | deleted, with their two external repos |
| 16 | `agent-report-contracts` runs `.agents/hooks/pre-commit-agent.sh`, which exits 0 because `.agents/assertions/` does not exist | hook and script deleted; re-add both with the assertion suite |
| 17 | `up` and `up-apps` run the same `docker compose` command | `up-apps` is a one-line alias of `up`; the documented name keeps working |
| 18 | The worker polls the empty queue every second | `DEFAULT_POLL_INTERVAL` 1.0 → 5.0, with the reason in the comment |
| 19 | One shared SQLite connection serializes API, worker and compute | documented in `docs/KNOWN_LIMITATIONS.md` with the upgrade threshold; no code change at this scale |

### Verified, not changed

- **14 (compose license header).** The 202 comment lines are exactly what the
  `insert-license` hook writes from `LICENSE` on every YAML file. Trimming them
  only works by excluding the compose files from the hook, which is a licensing
  policy change across the repo, not a cleanup. Left as is.
- **3, 4, 7, 8, 9, 10, 11** were fixed by #788: `deployed_at` is out of the
  idempotency key, `record_processed_event` writes and marks done in one
  transaction, and the snapshots, metrics-push, duplicate-DSN, batch-enqueue
  and O(n²) rework paths are gone.
- **Dead-lettered events** (an earlier audit pass, not in this list) stay as
  #803: a replay path is a new public interface rather than a patch.

## Verification Strategy

- `pytest tests/unit/` — all pass. New: `test_local_scripts.py` (both scripts
  read the configured values, `doctor-stack.sh` no longer uses the directory
  name) and `test_otlp_ingest_binds_loopback_by_default`.
- `pre-commit run --all-files`, `pre-commit validate-config`, `make doctor` —
  clean; the shift-left tool that needed PyYAML now runs from `awk`.
- `bash scripts/check-artifact-chain.sh origin/main HEAD` — intact.
- Live stack (`docker compose --profile core --profile apps up -d`, nine
  containers healthy):
  - `docker port otel-collector` and `lsof -iTCP:4317` show `127.0.0.1`.
  - Grafana recreated on `GRAFANA_PORT=3300`: `wait-healthy.sh` passes with the
    variable and fails on Grafana with the default — including when the value
    is only in `.env`.
  - `doctor-stack.sh` passes when run from a checkout path named
    `obs-name-check`; the old guess would have been `obs-name-check` against
    the real project `ufawkesobs`.
  - The generator's `app_metrics_*` series with `job="telemetry-generator"`
    reach the collector's `:8889` exporter.
  - `make up-apps` starts the same stack as `make up`.
- Findings 13, 16 and 18 are static (unused locals, an inert hook, a constant).
  Ruff's dummy-variable rule exempts the underscore name, which is why the
  locals survived; the worker tests pass their own interval, so the constant
  change is not on their path.

## Risk

- `OTLP_BIND_ADDRESS` defaults to loopback: a sender on another host stops
  reaching the collector until it is set. Deliberate, and documented in
  `docs/CHANGE_IMPACT_MAP.md`.
- Deleting the hooks removes guards for trees that do not exist here; a future
  `infra/kubernetes` or Terraform tree needs them back, and the agent-report
  hook needs re-adding with `.agents/assertions/`.
- A 5s poll adds up to 5s of ingest latency after a quiet period. DORA events
  are counted hourly, so this is invisible in the metrics.
- `up-apps` now depends on `up`; both stay in `.PHONY`.

Refs #803.
