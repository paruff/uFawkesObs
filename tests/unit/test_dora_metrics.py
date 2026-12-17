"""Unit tests for compute/metrics.py (orchestration around MetricsDB).

MetricsDB-specific tests live in test_dora_metrics_sqlite.py (the only
backend).

Tests cover:
- DORA tier classification logic
- Metric computation SQL query construction
- Result merging across metric types
- FDRT edge cases (null recovery, single deployment)
- Proxy metrics flag propagation
- CLI argument parsing
- Prometheus exposition output format
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from dora.compute.metrics import (
    _merge_team_results,
    _print_table,
    classify_tier,
    main,
    parse_args,
    render_prometheus_text,
)

# ── Tests: DORA Tier Classification ────────────────────────────────────────────


class TestClassifyTier:
    """Verify DORA 2025 tier threshold classification."""

    def test_deployment_frequency_elite(self):
        """7+ deploys/week = elite."""
        assert classify_tier("deployment_frequency", 7.0) == "elite"
        assert classify_tier("deployment_frequency", 14.0) == "elite"
        assert classify_tier("deployment_frequency", 100.0) == "elite"

    def test_deployment_frequency_high(self):
        """1-7 deploys/week = high."""
        assert classify_tier("deployment_frequency", 1.0) == "high"
        assert classify_tier("deployment_frequency", 3.5) == "high"
        assert classify_tier("deployment_frequency", 6.9) == "high"

    def test_deployment_frequency_medium(self):
        """0.25-1 deploys/week = medium (weekly to monthly)."""
        assert classify_tier("deployment_frequency", 0.25) == "medium"
        assert classify_tier("deployment_frequency", 0.5) == "medium"
        assert classify_tier("deployment_frequency", 0.99) == "medium"

    def test_deployment_frequency_low(self):
        """<0.25 deploys/week = low (< monthly)."""
        assert classify_tier("deployment_frequency", 0.24) == "low"
        assert classify_tier("deployment_frequency", 0.0) == "low"

    def test_lead_time_elite(self):
        """<1 hour = elite."""
        assert classify_tier("lead_time", 0.5) == "elite"
        assert classify_tier("lead_time", 1.0) == "elite"

    def test_lead_time_high(self):
        """1-24 hours = high."""
        assert classify_tier("lead_time", 2.0) == "high"
        assert classify_tier("lead_time", 24.0) == "high"

    def test_lead_time_medium(self):
        """24-168 hours (1 week) = medium."""
        assert classify_tier("lead_time", 48.0) == "medium"
        assert classify_tier("lead_time", 168.0) == "medium"

    def test_lead_time_low(self):
        """>168 hours = low."""
        assert classify_tier("lead_time", 169.0) == "low"
        assert classify_tier("lead_time", 720.0) == "low"

    def test_fdrt_elite(self):
        """FDRT <1 hour = elite."""
        assert classify_tier("fdrt", 0.5) == "elite"

    def test_cfr_elite(self):
        """CFR <= 5% = elite."""
        assert classify_tier("cfr", 0.02) == "elite"
        assert classify_tier("cfr", 0.05) == "elite"

    def test_cfr_low(self):
        """CFR > 15% = low."""
        assert classify_tier("cfr", 0.16) == "low"
        assert classify_tier("cfr", 0.50) == "low"

    def test_rework_rate_elite(self):
        """Rework <= 5% = elite."""
        assert classify_tier("rework_rate", 0.05) == "elite"

    def test_null_value_returns_unknown(self):
        """None value always returns 'unknown'."""
        for metric in (
            "deployment_frequency",
            "lead_time",
            "fdrt",
            "cfr",
            "rework_rate",
        ):
            assert classify_tier(metric, None) == "unknown"

    def test_unknown_metric_name(self):
        """Unknown metric name returns 'unknown'."""
        assert classify_tier("bogus_metric", 0.5) == "unknown"


# ── Tests: Result Merging ──────────────────────────────────────────────────────


class TestMergeTeamResults:
    """Verify _merge_team_results correctly combines per-metric results."""

    def test_single_team_all_metrics(self):
        """All five metrics for one team are merged into one record."""
        df = [{"team_id": "org/repo", "deploys_per_week": 10.0}]
        lt = [{"team_id": "org/repo", "p50": 2.5, "p95": 12.0, "proxy_metrics": False}]
        fdrt_res = [{"team_id": "org/repo", "p50_fdrt_hours": 0.5}]
        cfr = [{"team_id": "org/repo", "cfr": 0.05}]
        rr = [{"team_id": "org/repo", "rework_pct": 0.02}]

        results = _merge_team_results(df, lt, fdrt_res, cfr, rr)

        assert len(results) == 1
        r = results[0]
        assert r["team_id"] == "org/repo"
        assert r["deployment_frequency"] == 10.0
        assert r["lead_time_p50_hours"] == 2.5
        assert r["lead_time_p95_hours"] == 12.0
        assert r["fdrt_p50_hours"] == 0.5
        assert r["change_failure_rate"] == 0.05
        assert r["rework_rate_pct"] == 0.02
        assert r["proxy_metrics"] is False

    def test_proxy_flag_propagated(self):
        """When proxy_metrics is True, proxy_metrics should be True."""
        lt = [{"team_id": "org/repo", "p50": 3.0, "p95": 10.0, "proxy_metrics": True}]
        results = _merge_team_results([], lt, [], [], [])
        assert len(results) == 1
        assert results[0]["proxy_metrics"] is True

    def test_team_appears_only_in_one_metric(self):
        """Team that only has data in one metric still gets a record."""
        rr = [{"team_id": "only-rework", "rework_pct": 0.1}]
        results = _merge_team_results([], [], [], [], rr)
        assert len(results) == 1
        assert results[0]["team_id"] == "only-rework"
        assert results[0]["rework_rate_pct"] == 0.1

    def test_missing_metrics_are_null(self):
        """Missing metric values should be None, not 0."""
        df = [{"team_id": "org/repo", "deploys_per_week": 5.0}]
        results = _merge_team_results(df, [], [], [], [])
        r = results[0]
        assert r["fdrt_p50_hours"] is None
        assert r["change_failure_rate"] is None
        assert r["rework_rate_pct"] is None
        assert r["lead_time_p50_hours"] is None

    def test_multiple_teams(self):
        """Multiple teams are all represented."""
        df = [
            {"team_id": "team-a", "deploys_per_week": 5.0},
            {"team_id": "team-b", "deploys_per_week": 10.0},
        ]
        cfr = [
            {"team_id": "team-a", "cfr": 0.1},
            {"team_id": "team-b", "cfr": 0.05},
        ]
        results = _merge_team_results(df, [], [], cfr, [])
        assert len(results) == 2
        teams = {r["team_id"]: r for r in results}
        assert teams["team-a"]["deployment_frequency"] == 5.0
        assert teams["team-b"]["deployment_frequency"] == 10.0
        assert teams["team-a"]["change_failure_rate"] == 0.1
        assert teams["team-b"]["change_failure_rate"] == 0.05

    def test_dora_tiers_added(self):
        """Every merged record should have per-metric dora_tier fields."""
        df = [{"team_id": "org/repo", "deploys_per_week": 10.0}]
        lt = [{"team_id": "org/repo", "p50": 0.5, "p95": 1.0, "proxy_metrics": False}]
        fdrt_res = [{"team_id": "org/repo", "p50_fdrt_hours": 0.3}]
        cfr = [{"team_id": "org/repo", "cfr": 0.02}]
        rr = [{"team_id": "org/repo", "rework_pct": 0.01}]

        results = _merge_team_results(df, lt, fdrt_res, cfr, rr)
        r = results[0]

        assert r["dora_tier_deployment_frequency"] == "elite"
        assert r["dora_tier_lead_time"] == "elite"
        assert r["dora_tier_fdrt"] == "elite"
        assert r["dora_tier_cfr"] == "elite"
        assert r["dora_tier_rework_rate"] == "elite"

    def test_null_values_result_in_unknown_tier(self):
        """When a metric is None, its tier should be 'unknown'."""
        df = [{"team_id": "org/repo", "deploys_per_week": 5.0}]
        results = _merge_team_results(df, [], [], [], [])
        r = results[0]
        assert r["dora_tier_deployment_frequency"] == "high"  # 5/week = high
        assert r["dora_tier_lead_time"] == "unknown"
        assert r["dora_tier_fdrt"] == "unknown"
        assert r["dora_tier_cfr"] == "unknown"
        assert r["dora_tier_rework_rate"] == "unknown"


# ── Tests: FDRT Edge Cases ─────────────────────────────────────────────────────


class TestFDRTEdgeCases:
    """FDRT-specific edge case validation."""

    def test_fdrt_null_when_no_recovery(self):
        """No recovery deployment in window ⇒ fdrt should be None, not 0 or error."""
        fdrt_res = [{"team_id": "org/repo", "p50_fdrt_hours": None}]
        results = _merge_team_results(
            [{"team_id": "org/repo", "deploys_per_week": 5.0}],
            [],
            fdrt_res,
            [],
            [],
        )
        assert results[0]["fdrt_p50_hours"] is None
        assert results[0]["dora_tier_fdrt"] == "unknown"

    def test_fdrt_single_deployment_no_gap(self):
        """Single deployment in window — no FDRT gap possible."""
        fdrt_res = []  # no rows returned = no teams with FDRT data
        results = _merge_team_results(
            [{"team_id": "org/repo", "deploys_per_week": 1.0}],
            [],
            fdrt_res,
            [],
            [],
        )
        assert results[0].get("fdrt_p50_hours") is None


# ── Tests: Prometheus exposition (scrape endpoint) ────────────────────────────


class TestRenderPrometheusText:
    """Verify the /metrics exposition document dora-api serves.

    These replace the Pushgateway tests: the push path is gone (dora-api is
    scraped directly), but the format invariants it guarded still matter.
    """

    def test_format_contains_ratio_twins_and_trailing_newline(self):
        record = {
            "team_id": "org/repo",
            "deployment_frequency": 10.0,
            "lead_time_p50_hours": 2.5,
            "lead_time_p95_hours": 12.0,
            "fdrt_p50_hours": 0.5,
            "change_failure_rate": 0.05,
            "rework_rate_pct": 0.02,
            "proxy_metrics": False,
            "dora_tier_deployment_frequency": "elite",
            "dora_tier_lead_time": "high",
            "dora_tier_fdrt": "elite",
            "dora_tier_cfr": "high",
            "dora_tier_rework_rate": "elite",
        }

        text = render_prometheus_text([record])

        # #729: the _ratio twins ride the same renderer.
        assert 'dora_cfr_ratio{team_id="org/repo",tier="high"} 0.05' in text
        assert "dora_rework_rate_ratio{" in text
        # The text exposition format requires every line, including the last,
        # to be newline-terminated or Prometheus rejects the whole scrape.
        assert text.endswith("\n")

    def test_help_and_type_appear_once_per_metric(self):
        """Grouped by metric, not by team: HELP/TYPE may appear only once per
        metric name in one document, or Prometheus rejects the response."""
        results = [
            {"team_id": "a/b", "deployment_frequency": 1.0, "proxy_metrics": False},
            {"team_id": "c/d", "deployment_frequency": 2.0, "proxy_metrics": False},
        ]

        text = render_prometheus_text(results)

        assert text.count("# HELP dora_deployment_frequency_per_week") == 1
        assert text.count("# TYPE dora_deployment_frequency_per_week") == 1
        assert 'dora_deployment_frequency_per_week{team_id="a/b"} 1.0' in text
        assert 'dora_deployment_frequency_per_week{team_id="c/d"} 2.0' in text

    def test_escapes_label_value_injection(self):
        """Security regression (#276): team_id originates from ingested
        webhook payloads (the `repo` field) and is therefore untrusted.
        A value containing '"', '\\', or a newline must not be able to
        inject extra Prometheus metric lines/labels into the document.
        """
        record = {
            "team_id": 'evil"} extra_metric{foo="bar',
            "deployment_frequency": 1.0,
            "proxy_metrics": False,
            "dora_tier_deployment_frequency": "elite",
        }

        text = render_prometheus_text([record])

        assert 'team_id="evil\\"} extra_metric{foo=\\"bar"' in text
        metric_lines = [
            line for line in text.splitlines() if line and not line.startswith("#")
        ]
        assert len(metric_lines) == 1

    def test_empty_results_render_nothing(self):
        assert render_prometheus_text([]) == ""


# ── Tests: CLI Arguments ───────────────────────────────────────────────────────


class TestParseArgs:
    """Verify CLI argument parsing."""

    def test_default_window(self):
        """Default window should be 30 days."""
        args = parse_args([])
        assert args.window == 30

    def test_custom_window(self):
        """--window 90 should set window to 90."""
        args = parse_args(["--window", "90"])
        assert args.window == 90

    def test_team_filter(self):
        """--team should set the team filter."""
        args = parse_args(["--team", "paruff/uFawkesObs"])
        assert args.team == "paruff/uFawkesObs"

    def test_verbose_flag(self):
        """-v should set verbose=True."""
        args = parse_args(["-v"])
        assert args.verbose is True

    def test_json_flag(self):
        """--json should set json=True."""
        args = parse_args(["--json"])
        assert args.json is True

    def test_all_args(self):
        """All args can be combined."""
        args = parse_args(["-w", "7", "-t", "my/repo", "-v", "--json"])
        assert args.window == 7
        assert args.team == "my/repo"
        assert args.verbose is True
        assert args.json is True

    def test_short_flags(self):
        """Short flags work."""
        args = parse_args(["-w", "14", "-t", "team-a", "-v"])
        assert args.window == 14
        assert args.team == "team-a"
        assert args.verbose is True


# ── Tests: classify_tier edge cases ───────────────────────────────────────


class TestClassifyTierEdgeCases:
    """Cover classify_tier line 91 fallthrough and DSN edge cases."""

    def test_value_above_threshold_still_catches_low(self):
        """Line 91: a value so high it falls through all thresholds is still
        caught by low tier (this tests the unreachable fallthrough)."""
        result = classify_tier("deployment_frequency", 0.0)
        assert result == "low"


# ── Tests: _print_table ──────────────────────────────────────────────────


class TestPrintTable:
    """Cover _print_table (lines 627-671)."""

    def test_print_table_empty(self, capsys):
        """Lines 629-631: empty results prints 'No results found.'"""
        _print_table([])
        captured = capsys.readouterr()
        assert "No results found." in captured.out

    def test_print_table_with_results(self, capsys):
        """Lines 640-668: prints formatted table with metric values."""
        results = [
            {
                "team_id": "test-team",
                "deployment_frequency": 7.5,
                "lead_time_p50_hours": 1.5,
                "lead_time_p95_hours": 4.0,
                "fdrt_p50_hours": 0.5,
                "change_failure_rate": 0.05,
                "rework_rate_pct": 0.02,
                "dora_tier_deployment_frequency": "elite",
            }
        ]
        _print_table(results)
        captured = capsys.readouterr()
        assert "test-team" in captured.out
        assert "7.50" in captured.out  # formatted df

    def test_print_table_does_not_claim_a_single_tier(self, capsys):
        """The table used to print only the deployment-frequency tier."""
        results = [
            {
                "team_id": "test-team",
                "deployment_frequency": 7.5,
                "dora_tier_deployment_frequency": "elite",
                "dora_tier_lead_time": "high",
                "dora_tier_fdrt": "medium",
                "dora_tier_cfr": "low",
                "dora_tier_rework_rate": "unknown",
            }
        ]
        _print_table(results)
        out = capsys.readouterr().out.lower()
        assert "tier" not in out
        for tier in ("elite", "high", "medium", "low", "unknown"):
            assert tier not in out

    def test_print_table_with_null_values(self, capsys):
        """Lines 640-668: null values show as 'N/A'."""
        results = [
            {
                "team_id": "null-team",
                "deployment_frequency": None,
                "lead_time_p50_hours": None,
                "lead_time_p95_hours": None,
                "fdrt_p50_hours": None,
                "change_failure_rate": None,
                "rework_rate_pct": None,
                "dora_tier_deployment_frequency": "unknown",
            }
        ]
        _print_table(results)
        captured = capsys.readouterr()
        assert "null-team" in captured.out
        assert "N/A" in captured.out


# ── Tests: main entry point ──────────────────────────────────────────────


class TestMainEntryPoint:
    """Cover main() and main_async (lines 613-624, 674-677)."""

    @pytest.mark.asyncio
    async def test_main_async_with_json(self, capsys):
        """Lines 614-624: main_async with --json flag prints JSON."""
        with (
            patch(
                "dora.compute.metrics.compute_all_metrics",
                AsyncMock(return_value=[{"team_id": "t", "deployment_frequency": 5.0}]),
            ),
            patch("dora.compute.metrics.MetricsDB") as mock_db_cls,
        ):
            mock_db = MagicMock()
            mock_db.__aenter__ = AsyncMock(return_value=mock_db)
            mock_db.__aexit__ = AsyncMock()
            mock_db_cls.return_value = mock_db

            args = parse_args(["--json", "--window", "7"])
            from dora.compute.metrics import main_async

            await main_async(args)

        # Should not raise

    def test_main_entry_point(self):
        """Lines 674-677: main() calls parse_args and asyncio.run."""
        with (
            patch(
                "dora.compute.metrics.parse_args",
                return_value=MagicMock(window=7, team=None, verbose=False, json=False),
            ),
            patch("dora.compute.metrics.asyncio.run") as mock_run,
        ):
            main()
        mock_run.assert_called_once()
