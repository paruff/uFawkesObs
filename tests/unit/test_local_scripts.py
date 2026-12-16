"""The local helpers must read the stack's real configuration, not a copy of it.

`wait-healthy.sh` gates every deploy and rollback; `doctor-stack.sh` gates
`make up`. Both used to hardcode what compose.yaml now makes configurable.
"""

from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def test_wait_healthy_follows_the_configured_grafana_port():
    text = (SCRIPTS / "wait-healthy.sh").read_text()
    assert "localhost:${GRAFANA_PORT:-3000}/api/health" in text
    assert "localhost:3000/api/health" not in text


def test_wait_healthy_reads_grafana_port_from_the_env_file():
    """.env is where compose reads it; exporting it is not required."""
    text = (SCRIPTS / "wait-healthy.sh").read_text()
    assert "sed -n 's/^GRAFANA_PORT=//p'" in text


def test_doctor_matches_its_own_containers_by_compose_project_name():
    text = (SCRIPTS / "doctor-stack.sh").read_text()
    assert "label=com.docker.compose.project=$project" in text
    assert "basename" not in text
    assert "yq -p json -r '.name'" in text


def test_wait_healthy_rechecks_services_that_were_once_ready(tmp_path):
    """A service that passed on an earlier poll must be rechecked; otherwise
    a later crash goes unnoticed while another slow service comes up."""
    import os
    import subprocess

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    prom_count = tmp_path / "prom"
    grafana_count = tmp_path / "grafana"
    curl = bin_dir / "curl"
    curl.write_text(
        f"""#!/bin/sh
case "$*" in
  *localhost:9090/-/healthy*)
    n=0; [ -f "{prom_count}" ] && n=$(cat "{prom_count}")
    n=$((n + 1)); echo "$n" > "{prom_count}"
    [ "$n" -eq 1 ] ;;
  *localhost:3000/api/health*)
    n=0; [ -f "{grafana_count}" ] && n=$(cat "{grafana_count}")
    n=$((n + 1)); echo "$n" > "{grafana_count}"
    [ "$n" -ge 2 ] ;;
  *) exit 0 ;;
esac
"""
    )
    curl.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "WAIT_TIMEOUT": "2",
        "WAIT_INTERVAL": "1",
        "GRAFANA_PORT": "3000",
    }
    result = subprocess.run(
        [str(SCRIPTS / "wait-healthy.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 1, result.stdout + result.stderr
