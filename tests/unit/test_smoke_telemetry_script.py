"""The deploy smoke wrapper must round-trip without python3."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "smoke-telemetry.sh"


def _fake_curl(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  *"/v1/traces"*|*"/v1/logs"*|*"/v1/metrics"*) exit "${FAKE_POST_EXIT:-0}" ;;\n'
        "  *) printf '%s\\n' \"$*\" ;;\n"
        "esac\n"
    )
    curl.chmod(0o755)
    return bin_dir


def _run(tmp_path: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PATH": f"{_fake_curl(tmp_path)}:/usr/bin:/bin",
        "SMOKE_FORCE_SHELL": "1",
        "SMOKE_TIMEOUT": "3",
        **extra,
    }
    return subprocess.run(
        ["bash", str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_curl_fallback_round_trip(tmp_path: Path) -> None:
    result = _run(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS: traces, logs and metrics" in result.stdout
    assert result.stdout.count("arrived") == 3


def test_curl_fallback_fails_when_collector_rejects(tmp_path: Path) -> None:
    result = _run(tmp_path, FAKE_POST_EXIT="1")
    assert result.returncode != 0
    assert "could not send traces" in result.stderr
    assert "PASS:" not in result.stdout
