"""Regression guards for the OCR scan remediation plan (config/workflow fixes)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_agent_evals_does_not_run_on_pr_code_with_the_secret():
    workflow = _workflow("agent-evals.yml")
    triggers = workflow.get("on", workflow.get(True))
    assert "pull_request" not in triggers
    assert "schedule" in triggers
    assert "workflow_dispatch" in triggers


def test_agent_evals_caches_pip_against_the_unit_lock():
    workflow = _workflow("agent-evals.yml")
    steps = workflow["jobs"]["guardrails"]["steps"]
    setup = next(
        step
        for step in steps
        if str(step.get("uses", "")).startswith("actions/setup-python@")
    )
    assert setup["with"]["cache"] == "pip"
    assert "tests/unit/requirements.lock" in setup["with"]["cache-dependency-path"]


def test_artifact_chain_cancels_superseded_pr_runs():
    concurrency = _workflow("artifact-chain.yml")["concurrency"]
    assert "github.ref" in concurrency["group"]
    assert concurrency["cancel-in-progress"] is True


def test_pipeline_latest_check_key_is_not_prefixed_with_a_colon():
    pipeline = yaml.safe_load((ROOT / ".pipeline.yml").read_text(encoding="utf-8"))
    supply_chain = pipeline["stages"]["build"]["supply-chain"]
    assert ":latest-check" not in supply_chain
    assert supply_chain["latest-check"] is True


def test_report_lifecycle_ignore_is_root_anchored():
    nested = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", "docs/example-report.md"],
        cwd=ROOT,
    )
    root = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", "example-report.md"], cwd=ROOT
    )
    assert nested.returncode != 0, "nested *-report.md must not be ignored"
    assert root.returncode == 0, "root-level *-report.md must stay ignored"


def test_issue_template_uses_githubs_blank_issues_key():
    config = yaml.safe_load(
        (ROOT / ".github" / "ISSUE_TEMPLATE" / "config.yml").read_text(encoding="utf-8")
    )
    assert config.get("blank_issues_enabled") is True
    assert "blank_issues" not in config


def test_grafana_ini_has_no_dead_home_dashboard_path():
    ini = (ROOT / "config" / "grafana" / "grafana.ini").read_text(encoding="utf-8")
    assert "default_home_dashboard_path" not in ini


def test_telemetry_generator_wires_provider_shutdowns_on_sigterm():
    app = (ROOT / "apps" / "telemetry-generator" / "app.py").read_text(encoding="utf-8")
    assert "atexit.register(shutdown_providers)" in app
    assert "signal.signal(signal.SIGTERM" in app
    assert "for provider in (log_provider, meter_provider, trace_provider):" in app
    assert "provider.shutdown()" in app


def test_generated_reports_stay_gitignored():
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", "reports/chaos-report.md"],
        cwd=ROOT,
    )
    assert result.returncode == 0, "generated root reports/ artifacts must stay ignored"
