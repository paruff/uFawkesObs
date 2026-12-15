# Change Impact Map — uFawkesObs

> Check this before touching any service. Observability stacks have tight coupling:
> a Prometheus config change can silence all alerts; an OTEL route change can drop traces.
> Update this file whenever a new cross-service dependency is discovered.

---

## compose.yaml Changes

| If you change...                                            | You must also check / update...                                                                               |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| Any image version                                           | `docs/KNOWN_LIMITATIONS.md` for version-specific bugs; acceptance tests; PR description                       |
| Prometheus port (default 9090)                              | `config/grafana/provisioning/datasources/`, OTEL collector exporters, `docs/` port reference                  |
| Tempo port (default 3200 / 4317 / 4318)                     | OTEL collector `otlp` exporter endpoint, Grafana Tempo datasource URL                                         |
| Loki port (default 3100 / 9096)                             | OTEL collector `loki` exporter endpoint, Alloy `loki.write` endpoint, Grafana Loki datasource URL             |
| Alloy port (default 12345)                                  | Prometheus scrape config, `docs/` port reference, acceptance tests                                            |
| Alertmanager port (default 9093)                            | Prometheus `alerting.alertmanagers` config, Grafana Alertmanager datasource URL, `docs/` port reference       |
| Grafana port (default 3000)                                 | `scripts/` health checks, acceptance tests, `README.md`                                                       |
| Node Exporter port (default 9100)                           | Prometheus scrape config, `docs/` port reference, acceptance tests                                            |
| OTEL Collector ports (4317 gRPC / 4318 HTTP / 8889 metrics) | Any upstream services sending telemetry, Prometheus scrape config                                             |
| Volume mount paths                                          | `config/` file paths that reference them, `docs/runbooks/` backup procedures                                |
| Network name                                                | All services that reference it, `scripts/` that use `docker network inspect`                                  |
| Environment variable names                                  | `.env.example`, `docs/`, CI workflows that set them                                                           |
| Adding a new service                                        | Add healthcheck, add to acceptance tests, add Grafana datasource if applicable, update `docs/ARCHITECTURE.md` |
| Discord notifications (native `discord_configs`)            | `config/alertmanager/discord_webhook_url` (gitignored), the `discord-notifications` receiver in `config/alertmanager/alertmanager.yml`, `docs/alertmanager-operations.md` |
| Notification webhook env var (`SLACK_WEBHOOK_URL`) | `config/alertmanager/alertmanager.yml` receivers, `docs/alertmanager-operations.md`, `docs/KNOWN_LIMITATIONS.md` |
| Removing a service                                          | Check all `depends_on:` references, remove from acceptance tests, update `docs/`                              |
| Telemetry generator (apps profile)                          | Update acceptance tests that rely on it, update `README.md`                                                   |

---

## dashboards/ Changes

| If you change...                                                      | You must also check / update...                                                                 |
| --------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `dashboards/platform/ai-capabilities.json`                            | `config/prometheus/rules/ai-rules.yml` for matching recording rule names; `docs/ai-runbook.md` |
| Any dashboard in `dashboards/platform/` or `dashboards/services/`     | Grafana provisioning config (`config/grafana/provisioning/dashboards/`)                         |

---

## config/ Changes

| If you change...                                             | You must also check / update...                                                                                        |
| ------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| OTEL collector receiver endpoints                            | Upstream services sending to those endpoints                                                                           |
| OTEL collector exporter endpoints                            | Must match Compose service names and ports                                                                             |
| OTEL pipeline definitions                                    | All three: receivers, processors, exporters must be consistent                                                         |
| OTEL `filter/ai` or `attributes/ai` processors                | `config/prometheus/rules/ai-rules.yml` recording rules that consume the processed metrics                               |
| `metrics/ai` pipeline                                         | Prometheus scrape target at `otel-collector:8889` must be active; `config/prometheus/rules/ai-rules.yml` must exist    |
| Prometheus scrape targets                                    | Verify target service names match Compose service names exactly                                                        |
| Prometheus alert rules                                       | `docs/ai-runbook.md` — does the runbook cover this alert?                                                              |
| Self-monitoring TSDB capacity threshold (`2147483648` bytes) | Keep `config/prometheus/rules/ufawkesobs-self-monitoring.yml` and `dashboards/platform/ufawkesobs-health.json` aligned |
| Prometheus recording rules                                   | Any Grafana panels using the recording rule metric name                                                                |
| `config/prometheus/rules/ai-rules.yml`                       | Grafana AI capabilities dashboard panels that reference `ai:*` recording rules; `docs/ai-runbook.md`                   |
| Grafana datasource URLs                                      | Must use Compose service name, not `localhost`                                                                         |
| Grafana dashboard UIDs                                       | Any cross-dashboard links that reference the UID                                                                       |
| Tempo storage path                                           | Must match volume mount in `compose.yaml`                                                                              |
| Alloy config (`config/alloy/config.river`)                   | `loki.write` endpoint URL, Docker socket mount, data volume path                                                       |
| Loki config (`config/loki/loki.yaml`)                        | Retention settings, storage paths (must match `data/loki` volume)                                                      |
| Alertmanager config (`config/alertmanager/alertmanager.yml`) | Prometheus `alerting.alertmanagers` URL, test alert routing                                                            |

---

## Cross-Plane Impact (Integration with Other Fawkes Planes)

| If you change...                         | Impact on other planes                                                             |
| ---------------------------------------- | ---------------------------------------------------------------------------------- |
| OTEL Collector receiver port (4317/4318) | **uFawkesPipe**: Woodpecker pipeline telemetry and `notify-obs` deployment events are sent here; update its OTEL exporter config. This host publishes them on `127.0.0.1`; set `OTLP_BIND_ADDRESS=0.0.0.0` when uFawkesPipe runs on another host |
| Loki port (3100)                         | Any external log shippers or apps pushing logs via OTLP/HTTP must be updated       |
| Prometheus remote-write endpoint         | **fawkes**: Full IDP deployment may scrape this Prometheus                         |
| Grafana admin credentials format         | **uFawkesDevX**: Developer tooling that embeds Grafana panels                       |
| Network name in `compose.yaml`           | Other planes that join this network for cross-plane telemetry                      |

---

## Scripts Changes

| If you change...                     | You must also check...                                        |
| ------------------------------------ | ------------------------------------------------------------- |
| Port numbers in health check scripts | Must match `compose.yaml` exposed ports                       |
| Container name references            | Must match Compose service names (or use `docker compose ps`) |
| `tests/acceptance/`                  | All test files within that directory                           |
