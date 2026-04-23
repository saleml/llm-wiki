from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from llm_wiki.cli import main
from llm_wiki.ui import create_app


def _write(path: Path, *, pid: str, body: str, tags: list[str] | None = None, coverage: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    coverage_line = f'coverage: "{coverage}"\n' if coverage else ""
    path.write_text(
        "---\n"
        f'id: "{pid}"\n'
        f'title: "{pid}"\n'
        f"tags: {json.dumps(tags or ['topic/test'])}\n"
        f"{coverage_line}"
        "---\n\n"
        f"# {pid}\n\n## Summary\nS.\n\n## Related\n{body}\n",
        encoding="utf-8",
    )


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    _write(tmp_path / "a.md", pid="a", body="- [[b]]")
    _write(tmp_path / "b.md", pid="b", body="")
    _write(
        tmp_path / "stale.md",
        pid="stale",
        body="",
        coverage="low",
    )
    return tmp_path


def test_health_dashboard_renders(vault: Path) -> None:
    client = TestClient(create_app(vault))
    r = client.get("/health")
    assert r.status_code == 200
    assert "Vault health" in r.text
    # graph container is present; JS fetches graph.json separately
    assert 'id="graph"' in r.text


def test_health_graph_json_endpoint(vault: Path) -> None:
    client = TestClient(create_app(vault))
    r = client.get("/health/graph.json")
    assert r.status_code == 200
    data = r.json()
    # Every canonical id shows up as a node.
    ids = {n["id"] for n in data["nodes"]}
    assert {"a", "b", "stale"} <= ids
    # The a → b edge exists.
    assert {"from": "a", "to": "b"} in data["edges"]
