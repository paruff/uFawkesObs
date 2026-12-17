# Plan: Resolve the OCR scan findings

Triage and remediation plan for the local `ocr scan` run of 2026-12-17
(session `1790a8f5-162a-4381-8a8a-1cda53f69a87`, 32 comments: 6 high, 10
medium, 16 low). 135 of 194 files failed on provider 429/timeouts, so the
findings below are the actionable slice of a partial scan, not a repo-wide
verdict.

Live verification against the running Docker stack (2026-12-17):

- Core + apps + dora healthy (`./scripts/wait-healthy.sh`), `make lint-config`
  passes, `make smoke-telemetry` passes, all 11 Prometheus targets are up,
  `dora-api /health` is ok and `/metrics` serves DORA gauges.
- Grafana's `GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH` is
  `/etc/grafana/dashboards/platform/ufawkesobs-health.json`, so
  `default_home_dashboard_path` in `config/grafana/grafana.ini` is dead.
- `POST /event/batch` returns 422 (validation) while `POST //event/batch`
  returns 404, confirming the trailing-slash bug in the backfill script.
- `telemetry-generator` is running healthy; its providers are still not shut
  down on SIGTERM in `apps/telemetry-generator/app.py`.

## What changes

| # | Finding | Resolution |
|---|---------|------------|
| 1 | `agent-evals.yml` checks out and runs PR code with `ANTHROPIC_API_KEY` in scope (high, security) | drop the `pull_request` trigger, or require a reviewer-gated `environment`; keep `schedule` + `workflow_dispatch` |
| 2 | `scripts/backfill_dora_from_github.py:100` silently truncates days with >40 PRs before `--post` | paginate the day until exhausted, or abort before posting when truncation is detected; add a fetch test |
| 3 | `.pipeline.yml:272` key is `:latest-check` because of a stray leading colon | delete the colon |
| 4 | `.gitignore:72` `*-report.md` is matched at every depth | anchor as `/*-report.md` |
| 5 | `.github/ISSUE_TEMPLATE/config.yml:1` uses `blank_issues` instead of `blank_issues_enabled` | rename the key |
| 6 | `scripts/backfill_dora_from_github.py:129` builds `//event/batch` when `--post` has a trailing slash | `url.rstrip("/")` before joining |
| 7 | `apps/telemetry-generator/app.py:185` never shuts down Tracer/Meter/Logger providers | register SIGTERM/`atexit` shutdowns; optionally switch hot log lines to `%s` formatting |
| 8 | `config/grafana/grafana.ini:21` dead `default_home_dashboard_path` | delete the ini line; compose env already sets the real path |
| 9 | `dora/ingestion/processor/worker.py:140` `await on_event(...)` unguarded (moot in the API path, live in CLI/tests) | guard with `try/except` and add the `Awaitable` type hint |
| 10 | `dora/compute/metrics.py:377` CLI table prints only deployment-frequency tier while computing five | print all tiers or drop the tier column |
| 11 | `agent-evals.yml:63` installs pip deps uncached; `artifact-chain.yml:12` has no `concurrency` block | add `cache: pip` and a per-PR concurrency group |

### Verified, not changed

- `grafana.ini:26` env expansion and `root_url` localhost: Grafana expands
  `${ENV}`, and compose sets `GF_SECURITY_ADMIN_PASSWORD`; the stack is
  localhost-bound by design.
- `grafana.ini:16` SQLite, `metrics.py:154` `_to_float_or_none`, and
  `idempotency.py:22` type guard: stated single-instance scope and inputs
  guaranteed by callers/layers.
- `grafana.ini:43` missing `KNOWN_LIMITATIONS.md`: the file exists.
- `config/docker-compose.integration.yml:253` external network name: design
  choice for the local integration stack; revisit only for shared daemons.
- Metrics/table minor items (lines 120/162) are documentation/maintenance
  polish; leave unless touched for another reason.

### Out of scope

- 16 Dec dashboard findings (excluded from this scan) still need a manual
  pass: `service-errors.json` grouping/legend, `loki-overview.json`
  `loki_index_entries`.
- Files that failed the scan need a calmer quota (lower concurrency or
  pacing via `nim-proxy`) before another run is meaningful.

## Verification Strategy

- Unit tests: `scripts/backfill_dora_from_github.py` URL join and >40-PR day
  pagination/abort; `worker.py` callback failure path; any script touched via
  `tests/unit/test_local_scripts.py`; plus a live dry-run
  `uv run --no-project --python 3.12 python scripts/backfill_dora_from_github.py --days 3 paruff/uFawkesObs`
  so the real `gh` query proves the page size fits GraphQL node cost.
- `pre-commit run --files ...`, `shellcheck`, `actionlint`, Ruff/mypy.
- Live Docker stack after changes: `make up`, `./scripts/wait-healthy.sh`,
  `make lint-config`, `make smoke-telemetry`, `curl /health` on `dora-api`,
  `POST /event/batch` vs `POST //event/batch`, Grafana home dashboard loads,
  and stop/start `telemetry-generator` to confirm shutdown flushes.
- CI: workflow schema/actionlint, unit and acceptance smoke checks, and a
  green advisory OCR review on the PR.

Refs: local `ocr scan` session `1790a8f5-162a-4381-8a8a-1cda53f69a87`;
OCR workflow PR #806.
