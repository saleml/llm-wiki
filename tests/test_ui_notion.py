from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from llm_wiki.cli import main
from llm_wiki.ui import create_app


class _StubResponse:
    def __init__(self, text: str) -> None:
        self.content = [SimpleNamespace(text=text)]


class _StubClient:
    def __init__(self, builder) -> None:
        self._builder = builder
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return _StubResponse(self._builder(kwargs))


def _builder(_):
    return json.dumps(
        {
            "filename": "page",
            "title": "Page",
            "description": "",
            "summary": "",
            "tags": [],
        }
    )


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    CliRunner().invoke(main, ["--vault", str(tmp_path / "v"), "vault", "init"])
    return tmp_path / "v"


def _notion_shaped(tmp_path: Path) -> Path:
    root = tmp_path / "notion_export"
    root.mkdir()
    (root / "index.html").write_text("<html></html>", encoding="utf-8")
    (root / "Private 2b272ea4086380f68217c321f16145ee").mkdir()
    (root / "Private 2b272ea4086380f68217c321f16145ee" / "Foo 1234567890abcdef1234567890abcdef.md").write_text(
        "# Foo\n\nBody.\n", encoding="utf-8"
    )
    (root / "People d3d72ea4086382dfb0d8014512d331ec.md").write_text(
        "# People\n", encoding="utf-8"
    )
    (root / "People d3d72ea4086382dfb0d8014512d331ec_all.csv").write_text(
        "Name,Email\nFoo,foo@example.com\n", encoding="utf-8"
    )
    return root


def test_notion_landing_renders(vault: Path) -> None:
    app = create_app(vault, client_factory=lambda: _StubClient(_builder))
    client = TestClient(app)
    response = client.get("/notion")
    assert response.status_code == 200
    assert "Notion export" in response.text
    assert "MAIN HQ" in response.text  # the default excludes are surfaced


def test_notion_detect_reports_export_signals(
    vault: Path, tmp_path: Path
) -> None:
    src = _notion_shaped(tmp_path)
    app = create_app(vault, client_factory=lambda: _StubClient(_builder))
    client = TestClient(app)
    response = client.post("/notion/detect", data={"source": str(src)})
    assert response.status_code == 200
    text = response.text
    assert "markdown files" in text
    assert "UUID-suffixed filenames detected" in text
    assert "_all.csv" in text
    assert "index.html" in text


def test_notion_detect_rejects_missing_path(vault: Path, tmp_path: Path) -> None:
    app = create_app(vault, client_factory=lambda: _StubClient(_builder))
    client = TestClient(app)
    response = client.post(
        "/notion/detect", data={"source": str(tmp_path / "does-not-exist")}
    )
    assert response.status_code == 200
    assert "does not exist" in response.text


def test_notion_start_redirects_to_ingest_job(
    vault: Path, tmp_path: Path
) -> None:
    src = _notion_shaped(tmp_path)
    app = create_app(vault, client_factory=lambda: _StubClient(_builder))
    client = TestClient(app)
    response = client.post(
        "/notion/start", data={"source": str(src)}, follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/ingest/")
    # Give the background thread a moment to at least start.
    time.sleep(0.3)
