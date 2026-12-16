"""
Unit tests for the shipped DORA dashboards.

General Grafana conventions (uid prefix, no numeric datasource IDs,
schemaVersion) are already covered generically for every file under
dashboards/ by tests/unit/test_grafana_dashboards.py. These tests check
the DORA-specific expectations: shipped dashboards exist with the right
uids, and none of them reference the source repo's placeholder
"PostgreSQL" datasource uid instead of this repo's "ufawkesres-postgres".
"""

from __future__ import annotations

import json
import pathlib

import pytest

DASHBOARDS_DIR = pathlib.Path(__file__).resolve().parents[2] / "dashboards" / "platform"

EXPECTED_DASHBOARDS = {
    "dora-overview.json": "ufawkesobs-dora-overview",
}


class TestDoraDashboards:
    @pytest.mark.parametrize(
        "filename,expected_uid",
        EXPECTED_DASHBOARDS.items(),
        ids=list(EXPECTED_DASHBOARDS),
    )
    def test_dashboard_exists_with_expected_uid(self, filename, expected_uid):
        path = DASHBOARDS_DIR / filename
        assert path.exists(), f"Dashboard not found: {path}"
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        assert data.get("uid") == expected_uid

    @pytest.mark.parametrize(
        "filename", list(EXPECTED_DASHBOARDS), ids=list(EXPECTED_DASHBOARDS)
    )
    def test_dashboard_uses_repo_postgres_datasource(self, filename):
        """Source dashboards use a placeholder "PostgreSQL" uid — must be
        rewritten to this repo's "ufawkesres-postgres" datasource uid."""
        path = DASHBOARDS_DIR / filename
        raw = path.read_text(encoding="utf-8")
        assert '"PostgreSQL"' not in raw, (
            f"{filename} still references the placeholder PostgreSQL "
            "datasource uid instead of ufawkesres-postgres"
        )

    @pytest.mark.parametrize(
        "filename", list(EXPECTED_DASHBOARDS), ids=list(EXPECTED_DASHBOARDS)
    )
    def test_dashboard_tagged_ufawkesobs(self, filename):
        path = DASHBOARDS_DIR / filename
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        assert "ufawkesobs" in data.get("tags", [])

    def test_dora_metrics_skill_mentions_real_pipeline(self):
        skill_path = (
            pathlib.Path(__file__).resolve().parents[2]
            / ".agents"
            / "skills"
            / "dora-metrics"
            / "SKILL.md"
        )
        skill_text = skill_path.read_text(encoding="utf-8")
        assert "send-dora-deployment-event.sh" in skill_text
        assert "deployment_completed_total" not in skill_text
        assert "spanmetrics" not in skill_text.lower()
        assert "dora-api" in skill_text
        assert "send-dora-deployment-event.sh" in skill_text

    def test_dora_metrics_dashboard_panel_ids_unique_and_weekly_wording(self):
        path = DASHBOARDS_DIR / "dora-metrics.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = [panel.get("id") for panel in data["panels"]]
        assert len(ids) == len(set(ids)), "duplicate panel ids"
        freq = next(p for p in data["panels"] if p.get("id") == 1)
        assert "per week" in freq["description"]
        assert "per 30 days" not in freq["description"]
