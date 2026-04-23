from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from llm_wiki.cli import main
from llm_wiki.ui import create_app


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    # Seed one canonical page so top-tag stats have something to show.
    (tmp_path / "kg").mkdir()
    (tmp_path / "kg" / "graph-review.md").write_text(
        "---\n"
        'id: "kg/graph-review"\n'
        'title: "Graph Review"\n'
        "tags:\n  - topic/kg\n  - kind/concept\n"
        'coverage: "high"\n'
        "---\n\n"
        "# Graph Review\n\n## Summary\nS.\n\n## Related\n",
        encoding="utf-8",
    )
    return tmp_path


def test_health_endpoint(vault: Path) -> None:
    client = TestClient(create_app(vault))
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["vault"] == str(vault.resolve())
    assert payload["schema_version"] == 1


def test_home_renders_stats(vault: Path) -> None:
    client = TestClient(create_app(vault))
    response = client.get("/")
    assert response.status_code == 200
    html = response.text
    # Key identifiers from the stats cards
    assert "pages" in html.lower()
    assert "topic/kg" in html
    assert "kind/concept" in html
    # Coverage bucket rendered for the seeded page
    assert "high" in html


def test_home_shows_uninitialized_when_no_vault(tmp_path: Path) -> None:
    # Vault dir exists but .llm-wiki/schema.yaml is absent
    client = TestClient(create_app(tmp_path))
    response = client.get("/api/health")
    assert response.json()["schema_version"] is None
