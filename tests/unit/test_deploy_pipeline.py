"""
Unit tests guarding the LB-04 rollback drill wiring (#182).

These tests lock in the conditions in `.github/workflows/deploy.yml` that the
rollback drill in `docs/ROLLBACK_DRILL.md` depends on:

* a bad `config/otel/**` (or `config/alertmanager/**`) commit is classified as
  `non_reloadable_config`, so it takes the `deploy-compose-restart` path rather
  than the config-reload path;
* `deploy-compose-restart` requires the `compose-restart` environment approval;
* `post-deploy-verify` probes the host health script with a bounded timeout;
* the `rollback` job fires only when `post-deploy-verify` fails, is pinned to a
  released `reusable-rollback` workflow, and receives all four deploy secrets.

Run:  pytest tests/unit/test_deploy_pipeline.py -v
      (no running stack required — reads YAML statically)
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

import pytest
import yaml

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEPLOY_WORKFLOW_PATH = PROJECT_ROOT / ".github" / "workflows" / "deploy.yml"

BAD_DRILL_PATHS: tuple[str, ...] = (
    "config/otel/collector.yaml",
    "config/alertmanager/alertmanager.yml",
)


def _load_workflow(path: pathlib.Path) -> dict[str, Any]:
    if not path.exists():
        pytest.fail(f"Expected file not found: {path}")
    text = path.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    if True in doc:  # PyYAML 1.1 parses the GitHub `on:` key as boolean True
        doc["on"] = doc.pop(True)
    return doc


def _glob_to_regex(pattern: str) -> str:
    """Translate a glob supporting `**` (crossing directories) to a regex."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if i + 1 < len(pattern) and pattern[i + 1] == "*":
                if i + 2 < len(pattern) and pattern[i + 2] == "/":
                    out.append("(?:[^/]+/)*")
                    i += 3
                else:
                    out.append("(?:.*)")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            end = pattern.find("]", i)
            if end != -1:
                out.append(pattern[i : end + 1])
                i = end + 1
            else:
                out.append("\\[")
                i += 1
        else:
            out.append(re.escape(ch))
            i += 1
    return "".join(out)


def _in_group(patterns: list[str], path: str) -> bool:
    """Return whether `path` matches a dorny/paths-filter group's patterns."""
    matched = False
    for raw in patterns:
        negated = raw.startswith("!")
        pattern = raw[1:] if negated else raw
        hit = re.fullmatch(_glob_to_regex(pattern), path) is not None
        if negated and hit:
            return False
        matched = matched or hit
    return matched


@pytest.fixture(scope="module")
def deploy_workflow() -> dict[str, Any]:
    """Return the parsed GitOps Reconciliation Deploy workflow."""
    return _load_workflow(DEPLOY_WORKFLOW_PATH)


@pytest.fixture(scope="module")
def path_filters(
    deploy_workflow: dict[str, Any],
) -> dict[str, list[str]]:
    """Return the detect-changes path-filter groups as name to patterns."""
    steps = deploy_workflow["jobs"]["detect-changes"]["steps"]
    filter_step = next(step for step in steps if step.get("id") == "filter")
    filters_block: str = filter_step["with"]["filters"]
    return yaml.safe_load(filters_block)


class TestDeployTrigger:
    """Deploy must be driven solely by the post-merge acceptance gate (LB-05).

    The former `push` trigger dispatched runs whose deploy secrets were always
    unavailable (see #183), so it only produced red runs. The authoritative
    deploy now fires from the `workflow_run` event of the Acceptance Full
    (Post-Merge) workflow.
    """

    def test_deploy_has_no_push_trigger(self, deploy_workflow: dict[str, Any]) -> None:
        assert "push" not in deploy_workflow["on"], (
            "deploy.yml must not trigger on push — push-triggered runs always "
            "failed with empty deploy secrets (#183)"
        )

    def test_deploy_is_gated_on_acceptance_full(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        run = deploy_workflow["on"]["workflow_run"]
        assert "Acceptance Full (Post-Merge)" in run["workflows"]
        assert "completed" in run["types"]
        assert "main" in run["branches"]


class TestTagBasedDeployRollback:
    """Tag-based deploy/rollback (LB-04 redesign): deploy targets an immutable
    ``deploy-<ts>-<sha>`` tag; rollback checks out the ``deploy-latest-good``
    tag on the host. Neither ever pushes to ``main`` — this replaces the
    ``git revert HEAD`` + host push design that conflicted with branch
    protection (see docs/DEPLOYMENT_STRATEGY.md).
    """

    def test_tag_candidate_job_gated_on_acceptance_success(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        job = deploy_workflow["jobs"]["tag-candidate"]
        assert "workflow_run.conclusion == 'success'" in job.get("if", "")

    def test_tag_candidate_pushes_immutable_deploy_tag(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        steps = deploy_workflow["jobs"]["tag-candidate"]["steps"]
        joined = "\n".join(str(step) for step in steps)
        assert "deploy-" in joined
        assert "git tag" in joined
        assert "git push origin" in joined

    def test_deploy_jobs_need_tag_candidate_and_checkout_its_tag(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        for job_name in ("deploy-config-reload", "deploy-compose-restart"):
            job = deploy_workflow["jobs"][job_name]
            assert "tag-candidate" in job["needs"], (
                f"{job_name} must depend on tag-candidate to receive DEPLOY_TAG"
            )
            steps = job["steps"]
            joined = "\n".join(str(step) for step in steps)
            assert "git pull --ff-only origin main" not in joined, (
                f"{job_name} must check out the candidate tag, not pull main"
            )
            assert "git checkout" in joined
            assert "DEPLOY_TAG" in joined

    def test_post_deploy_verify_promotes_latest_good_on_success(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        job = deploy_workflow["jobs"]["post-deploy-verify"]
        assert "tag-candidate" in job["needs"]
        steps = job["steps"]
        joined = "\n".join(str(step) for step in steps)
        assert "deploy-latest-good" in joined
        assert "--force" in joined

    def test_rollback_requires_post_deploy_verify(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        job = deploy_workflow["jobs"]["rollback"]
        needs = job.get("needs", [])
        if isinstance(needs, str):
            needs = [needs]
        assert "post-deploy-verify" in needs

    def test_rollback_fires_only_when_verify_fails(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        condition = deploy_workflow["jobs"]["rollback"].get("if", "")
        assert "failure()" in condition
        assert "needs.post-deploy-verify.result" in condition
        assert "'failure'" in condition

    def test_rollback_is_inline_job_checking_out_latest_good(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        job = deploy_workflow["jobs"]["rollback"]
        assert "steps" in job, (
            "rollback is now an inline job, not a reusable-workflow call"
        )
        joined = "\n".join(str(step) for step in job["steps"])
        assert "deploy-latest-good" in joined
        assert "git checkout" in joined
        assert "docker compose --profile core up -d" in joined

    def test_rollback_runs_telemetry_smoke_with_legacy_fallback(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        joined = "\n".join(
            str(step) for step in deploy_workflow["jobs"]["rollback"]["steps"]
        )
        assert "./scripts/smoke-telemetry.sh" in joined
        assert "python3 tests/smoke/smoke_telemetry.py" in joined

    def test_rollback_never_pushes_git_state(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        """Rollback is read-only from git's perspective: it only fetches tags
        and checks one out — no git push, no git revert, on the runner or the
        host. This is what makes it immune to main's branch protection."""
        joined = "\n".join(
            str(step) for step in deploy_workflow["jobs"]["rollback"]["steps"]
        )
        assert "git push" not in joined
        assert "git revert" not in joined

    def test_rollback_does_not_grant_contents_write(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        """Rollback only reads tags over SSH on the host — no runner-side git
        write ever happens, so the job token should be read-only."""
        job_perms = deploy_workflow["jobs"]["rollback"].get("permissions", {})
        assert job_perms != "write-all"
        if isinstance(job_perms, dict):
            assert job_perms.get("contents") != "write"

    def test_no_push_to_main_anywhere_in_deploy_workflow(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        """Core regression guard: nothing in this workflow pushes to main —
        deploy and rollback both operate purely on tags."""
        joined = "\n".join(str(job) for job in deploy_workflow["jobs"].values())
        assert "push origin main" not in joined
        assert "push origin HEAD:main" not in joined


class TestPostDeployVerify:
    """The drill relies on post-deploy-verify being a real, bounded health gate."""

    def test_verify_waits_for_a_deploy_job(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        verify = deploy_workflow["jobs"]["post-deploy-verify"]
        assert {"deploy-config-reload", "deploy-compose-restart"} <= set(
            verify["needs"]
        )
        assert "always()" in verify.get("if", "")

    def test_verify_has_bounded_timeout(self, deploy_workflow: dict[str, Any]) -> None:
        timeout = deploy_workflow["jobs"]["post-deploy-verify"].get("timeout-minutes")
        assert timeout is not None and int(timeout) > 0

    def test_verify_probes_host_health_script(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        steps = deploy_workflow["jobs"]["post-deploy-verify"]["steps"]
        joined = "\n".join(str(step) for step in steps)
        assert "wait-healthy.sh" in joined
        assert "localhost:8888" in joined

    def test_verify_uses_telemetry_smoke_wrapper(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        joined = "\n".join(
            str(step) for step in deploy_workflow["jobs"]["post-deploy-verify"]["steps"]
        )
        assert "./scripts/smoke-telemetry.sh" in joined
        assert "skipping telemetry smoke check" not in joined


class TestDrillPathClassification:
    """The drill's bad-deploy recipe must hit the compose-restart path."""

    @pytest.mark.parametrize("bad_path", BAD_DRILL_PATHS)
    def test_bad_config_is_non_reloadable(
        self,
        deploy_workflow: dict[str, Any],
        path_filters: dict[str, list[str]],
        bad_path: str,
    ) -> None:
        assert _in_group(path_filters["non_reloadable_config"], bad_path)
        assert not _in_group(path_filters["reload"], bad_path)
        assert not _in_group(path_filters["compose"], bad_path)

    def test_bad_config_triggers_compose_restart_environment(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        job = deploy_workflow["jobs"]["deploy-compose-restart"]
        assert job.get("environment") == "compose-restart"
        assert "non_reloadable_config_changed" in job.get("if", "")

    def test_prometheus_stays_on_config_reload_path(
        self, path_filters: dict[str, list[str]]
    ) -> None:
        known_path = "config/prometheus/prometheus.yml"
        assert _in_group(path_filters["reload"], known_path)
        assert not _in_group(path_filters["non_reloadable_config"], known_path)


class TestFilterPredicateQuantifier:
    """dorny/paths-filter's default quantifier ('some') ORs all patterns, so a
    '!…' exclusion compiles to an inverted *inclusion* — "any path not under
    config/prometheus/**". non_reloadable_config therefore matched every
    changed file in any non-empty diff: config-reload never ran once and every
    merge was routed to compose-restart (#381). The negation patterns only
    mean what _in_group above simulates when the action itself runs with
    'some-with-excludes', so pin that input here.
    """

    def _filter_step(self, deploy_workflow: dict[str, Any]) -> dict[str, Any]:
        steps = deploy_workflow["jobs"]["detect-changes"]["steps"]
        return next(step for step in steps if step.get("id") == "filter")

    def test_detect_changes_pins_some_with_excludes(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        with_block = self._filter_step(deploy_workflow)["with"]
        assert with_block.get("predicate-quantifier") == "some-with-excludes", (
            "without 'some-with-excludes', exclusion patterns under the default "
            "'some' quantifier invert into inclusions and non_reloadable_config "
            "matches every changed file (#381)"
        )

    def test_non_reloadable_group_actually_contains_exclusions(
        self, path_filters: dict[str, list[str]]
    ) -> None:
        assert any(
            pattern.startswith("!") for pattern in path_filters["non_reloadable_config"]
        ), (
            "non_reloadable_config relies on '!' exclusions — if they are gone, "
            "the pinned quantifier above should be re-evaluated with them"
        )


class TestCommentSummary:
    """Commit comments must explain why deploy did or did not happen."""

    def test_comment_summary_always_runs(self, deploy_workflow: dict[str, Any]) -> None:
        assert deploy_workflow["jobs"]["comment-summary"].get("if") == "always()"

    def test_comment_summary_mentions_acceptance_gate_skip_reason(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        joined = "\n".join(
            str(step) for step in deploy_workflow["jobs"]["comment-summary"]["steps"]
        )
        assert "Acceptance Full gate did not pass" in joined
        assert "workflow_run.conclusion" in joined

    def test_comment_summary_mentions_no_deployable_changes(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        joined = "\n".join(
            str(step) for step in deploy_workflow["jobs"]["comment-summary"]["steps"]
        )
        assert "no deployable compose/config/dashboard changes were detected" in joined
        assert "Changed paths: compose=" in joined


class TestSSHPinnedHostKey:
    """Every SSH deploy/rollback path must pin the host key.

    The old `ssh-keyscan` TOFU fallback accepted whatever key answered, so an
    on-path attacker on the first run received DEPLOY_KEY and served the
    deploy a repo of their choosing."""

    @pytest.mark.parametrize(
        "workflow_path",
        [
            PROJECT_ROOT / ".github" / "workflows" / "deploy.yml",
            PROJECT_ROOT / ".github" / "workflows" / "cfr-rollback.yml",
        ],
    )
    def test_no_ssh_keyscan_anywhere(self, workflow_path: pathlib.Path) -> None:
        text = workflow_path.read_text(encoding="utf-8")
        # Only the invocation counts: error messages naming the removed
        # fallback are fine.
        assert not re.search(r"^\s*ssh-keyscan\b", text, re.MULTILINE), (
            f"{workflow_path.name}: ssh-keyscan TOFU fallback must stay removed"
        )

    def test_every_ssh_job_validates_host_key(
        self, deploy_workflow: dict[str, Any]
    ) -> None:
        ssh_jobs = [
            (name, job)
            for name, job in deploy_workflow["jobs"].items()
            if "Add deploy host to known_hosts"
            in "\n".join(str(s.get("name", "")) for s in job.get("steps", []))
        ]
        assert ssh_jobs, "no SSH deploy jobs found — did the deploy jobs move?"
        for name, job in ssh_jobs:
            joined = "\n".join(str(s) for s in job.get("steps", []))
            assert "DEPLOY_HOST_KEY" in joined, (
                f"job {name} uses SSH but never checks DEPLOY_HOST_KEY"
            )
            assert "refusing to trust an unverified host key" in joined or (
                "Missing DEPLOY_HOST_KEY" in joined
            ), f"job {name} has no hard failure when DEPLOY_HOST_KEY is unset"


def test_workflows_do_not_cancel_in_progress_acceptance_or_deploy() -> None:
    """A newer docs-only merge must not cancel an older run whose result still
    gates reconciliation of a config change."""
    for name in ("ci-acceptance-full.yml", "deploy.yml"):
        workflow = yaml.safe_load(
            (PROJECT_ROOT / ".github" / "workflows" / name).read_text()
        )
        assert workflow["concurrency"]["cancel-in-progress"] is False, name
