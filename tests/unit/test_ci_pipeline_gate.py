"""Unit tests guarding the Pre-Merge Pipeline gate (ci-pipeline.yml).

Locks in two properties:

* the pipeline-complete gate only passes when every stage reported 'success'
  — the old check compared against the literal 'failure' only, so a cancelled
  or timed-out stage printed "✅ Pipeline PASSED" and the required check went
  green;
* the stages removed as duplicates (Build & Validate; ci.yml's push-only
  pre-commit run) stay removed — their work lives in ci-quality's required
  "Validate Configs"/"Supply Chain" and ci-pipeline's own Pre-flight.

Run:  pytest tests/unit/test_ci_pipeline_gate.py -v
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
import yaml

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
PIPELINE_PATH = PROJECT_ROOT / ".github" / "workflows" / "ci-pipeline.yml"
CI_PATH = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"

STAGES = ("preflight", "lint", "security", "dependency-review")


def _load(path: pathlib.Path) -> dict[str, Any]:
    if not path.exists():
        pytest.fail(f"Expected file not found: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture
def pipeline() -> dict[str, Any]:
    return _load(PIPELINE_PATH)


@pytest.fixture
def gate_run(pipeline: dict[str, Any]) -> str:
    job = pipeline["jobs"]["pipeline-complete"]
    steps = {s.get("id") or s.get("name"): s for s in job["steps"]}
    step = next(s for name, s in steps.items() if name and "Check results" in str(name))
    return str(step["run"])


def test_gate_requires_every_stage_to_be_success(
    pipeline: dict[str, Any], gate_run: str
) -> None:
    needs = pipeline["jobs"]["pipeline-complete"]["needs"]
    assert set(needs) == set(STAGES), f"unexpected pipeline stages: {needs}"
    for stage in STAGES:
        assert f"${{{{ needs.{stage}.result }}}}" in gate_run, (
            f"gate does not check needs.{stage}.result"
        )
    # Only 'success' passes: the literal-failure check let cancelled/skipped
    # stages print "✅ Pipeline PASSED".
    assert '== "failure"' not in gate_run
    assert '== "success"' in gate_run
    assert "exit 1" in gate_run


def test_gate_fail_path_reports_the_stage(gate_run: str) -> None:
    # The failure output must name the stage and its result, so a red run is
    # diagnosable from the required-check summary alone.
    assert "❌ ${name}: ${result}" in gate_run


def test_build_stage_stays_removed(pipeline: dict[str, Any]) -> None:
    """Build & Validate duplicated ci-quality's required Validate Configs and
    Supply Chain jobs (its coverage gate is disabled here). If it comes back,
    it must replace one of those, not run alongside them."""
    assert "build" not in pipeline["jobs"]


def test_ci_workflow_has_no_push_only_pre_commit_job() -> dict[str, Any]:
    """ci.yml's push-only 'Pre-commit Hooks (All Files)' duplicated ci-pipeline's
    Pre-flight (which runs all files on push plus the pre-push stage). The
    required check 'Pre-commit Hooks' is the pull_request job and stays."""
    ci = _load(CI_PATH)
    assert "Pre-commit Hooks (All Files)" not in str(ci["jobs"])
    assert set(ci["jobs"]) == {"pre-commit-changed"}
    return ci


def test_ci_pr_job_still_reports_the_required_check_name() -> None:
    # Branch protection on main requires "Pre-commit Hooks"; renaming this job
    # makes every PR unmergeable.
    ci = _load(CI_PATH)
    job = ci["jobs"]["pre-commit-changed"]
    assert job["name"] == "Pre-commit Hooks"
