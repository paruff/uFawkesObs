# Plan: Resolve the remaining repository-audit findings

Second PR from the ponytail-audit pass (the first, #788, covered the CI gate,
the deploy host key and DORA ingest). Each finding below was re-checked
against the code before changing anything.

## What changes

| # | Finding | Resolution |
|---|---------|------------|
| 1 | `scripts/shift-left.sh` parses `.pre-commit-config.yaml` with `python3` + PyYAML, a dependency nothing declares | `install-tools.sh` installs PyYAML when `python3 -c 'import yaml'` fails; the script's error names the package |
| 2 | `wait-healthy.sh` hardcoded `localhost:3000`, so `GRAFANA_PORT` broke every deploy and rollback | host URL uses `${GRAFANA_PORT:-3000}` |
| 4 | `doctor-stack.sh` guessed the compose project from the checkout directory name, so a clone in another path reported its own containers as a port conflict | reads `.name` from the same compose config it already evaluates |
| 6 | OTLP 4317/4318 published on every interface, and the collector accepts unauthenticated OTLP | bind `127.0.0.1` by default via a new `OTLP_BIND_ADDRESS` knob; docs and `.env.example` updated |
| 9 | An event that exhausts its retries is marked `error`; nothing reads, counts or replays it | too large for this PR (needs a public interface): issue #803 |
| 11/16 | Ten pre-commit hooks can never match a file here (Go, Terraform, Kubernetes, Kustomize, ArgoCD, Helm; `infra/`, `platform/`, `*.tf`, `*.go` and `scripts/render-all-applications.sh` do not exist) | deleted, along with their two external repos |
| 15 | The 202-line header at the top of `compose.yaml` | not a defect: `insert-license` writes exactly that from `LICENSE` on every YAML file; trimming it is re-added on the next run. No change |
| 17 | `up` and `up-apps` run the same `docker compose` command | `up-apps` is now a one-line alias of `up`; the documented name keeps working |
| 19 | The telemetry generator hardcoded `otel-collector:4317`, ignoring `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_SERVICE_NAME` that compose sets | reads both from the environment; derives `insecure` from the URL scheme |

Follow-up still open: the audit's `docs/CONTRACTS.md` note that `dora/compute/`
processes the queue asynchronously (it is deleted) belongs with #803's docs
sweep.

## Verification Strategy

- `pytest tests/unit/` — 738 passed. New: `test_local_scripts.py` (both
  scripts read the configured values), `test_otlp_ingest_binds_loopback_by_default`.
- `pre-commit run --all-files` and `pre-commit validate-config` — clean after
  the hook deletion; `shift-left-parity` still reports 35 hooks, 31 run in CI.
- `make doctor` — passes, including the shift-left tool that needs PyYAML.
- Live stack (`docker compose --profile core --profile apps up -d`, all nine
  containers up):
  - `docker port otel-collector` and `lsof -iTCP:4317` show `127.0.0.1` for
    4317/4318; `OTLP_BIND_ADDRESS=0.0.0.0` renders the all-interfaces form.
  - Grafana recreated on `GRAFANA_PORT=3300`: `wait-healthy.sh` passes with
    `GRAFANA_PORT=3300` and fails on Grafana with the default, so the variable
    is what makes it pass.
  - `doctor-stack.sh` run from a checkout path named `obs-name-check` passes;
    the old directory-name guess would have been `obs-name-check` against the
    real project `ufawkesobs`.
  - The telemetry generator exports to the collector: `app_metrics_*` series
    with `job="telemetry-generator"` are on the collector's :8889 exporter.
  - `make up-apps` starts the same stack as `make up`.
- Finding 15 was checked by running the `insert-license` hook over
  `compose.yaml`: it passes because the header is the hook's own output.

## Risk

- `OTLP_BIND_ADDRESS` defaults to loopback: any sender on another host — the
  uFawkesPipe plane, a NAS deployment — stops reaching the collector until the
  knob is set. Deliberate (unauthenticated ingest), and called out in
  `docs/CHANGE_IMPACT_MAP.md`.
- Deleting the hooks removes a guard for files that do not exist here; a future
  `infra/kubernetes` or Terraform tree will need them back.
- `up-apps` now depends on `up`; both remain in `.PHONY`.

Refs #803.
