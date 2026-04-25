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


def test_home_warns_when_anthropic_key_missing(
    vault: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    # Real-client path; no factory override.
    client = TestClient(create_app(vault))
    health = client.get("/api/health").json()
    assert health["llm_ok"] is False
    assert "ANTHROPIC_API_KEY" in (health["llm_reason"] or "")
    home = client.get("/")
    assert "Anthropic API not configured" in home.text


def test_ingest_post_renders_friendly_error_when_no_key(
    vault: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    src = tmp_path / "src"
    src.mkdir()
    (src / "x.md").write_text("# X\nbody\n", encoding="utf-8")
    client = TestClient(create_app(vault))
    response = client.post(
        "/ingest", data={"source": str(src)}, follow_redirects=False
    )
    assert response.status_code == 503
    assert "Anthropic API not configured" in response.text


def test_notion_start_renders_friendly_error_when_no_key(
    vault: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    src = tmp_path / "src"
    src.mkdir()
    (src / "x.md").write_text("# X\n", encoding="utf-8")
    client = TestClient(create_app(vault))
    response = client.post(
        "/notion/start", data={"source": str(src)}, follow_redirects=False
    )
    assert response.status_code == 503
    assert "Anthropic API not configured" in response.text


def test_all_get_routes_smoke_test(vault: Path) -> None:
    """Hit every GET endpoint to catch template render errors."""

    client = TestClient(create_app(vault))
    paths = [
        "/",
        "/api/health",
        "/ingest",
        "/notion",
        "/tags",
        "/review",
        "/organize",
        "/health",
        "/health/graph.json",
    ]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, f"GET {path} returned {response.status_code}: {response.text[:200]}"
