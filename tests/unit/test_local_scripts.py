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
