"""The failed-event queue must be replayed by the next send."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts" / "send-dora-deployment-event.sh"
)


def test_failed_event_is_replayed_before_next_event(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'if [ "${FAKE_CURL_FAIL:-0}" = "1" ]; then exit 22; fi\n'
        'printf "%s\\n" "$*" >> "${FAKE_CURL_LOG}"\n'
    )
    curl.chmod(0o755)
    queue = tmp_path / "queue.jsonl"
    log = tmp_path / "curl.log"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "DORA_REPO": "acme/shop",
        "DORA_SERVICE": "web",
        "DORA_ENVIRONMENT": "production",
        "DORA_STATUS": "success",
        "DORA_PIPELINE_URL": "https://ci.example.com/run/1",
        "DORA_FAILED_EVENTS_PATH": str(queue),
        "FAKE_CURL_LOG": str(log),
    }

    first = {**env, "DORA_COMMIT_SHA": "a" * 40, "FAKE_CURL_FAIL": "1"}
    subprocess.run(["bash", str(SCRIPT)], env=first, check=True, capture_output=True)
    assert queue.read_text().strip().startswith("{")

    second = {
        **env,
        "DORA_COMMIT_SHA": "b" * 40,
        "FAKE_CURL_FAIL": "0",
        "DORA_PIPELINE_URL": "https://ci.example.com/run/2",
    }
    subprocess.run(["bash", str(SCRIPT)], env=second, check=True, capture_output=True)

    sent = log.read_text()
    assert "a" * 40 in sent
    assert "b" * 40 in sent
    assert sent.index("a" * 40) < sent.index("b" * 40)
    assert queue.read_text() == ""
