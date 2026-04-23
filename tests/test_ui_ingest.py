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


def _builder(kwargs):
    return json.dumps(
        {
            "filename": "page",
            "title": "Page",
            "description": "Desc.",
            "summary": "Summary.",
            "tags": ["topic/x"],
        }
    )


def _wait_for_phase(client, job_id, phase, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/ingest/{job_id}", follow_redirects=False)
        # A finished bg job redirects via JS; read the raw HTML which shows phase.
        if phase in response.text:
            return response
        time.sleep(0.1)
    raise AssertionError(f"Job {job_id} never reached phase {phase!r}")


@pytest.fixture
def vault_and_source(tmp_path: Path) -> tuple[Path, Path]:
    CliRunner().invoke(main, ["--vault", str(tmp_path / "vault"), "vault", "init"])
    source = tmp_path / "source"
    source.mkdir()
    (source / "alpha.md").write_text("# Alpha\n\nBody of alpha.\n", encoding="utf-8")
    (source / "beta.md").write_text("# Beta\n\nBody of beta.\n", encoding="utf-8")
    return tmp_path / "vault", source


def test_ingest_form_renders(vault_and_source: tuple[Path, Path]) -> None:
    vault, _ = vault_and_source
    app = create_app(vault, client_factory=lambda: _StubClient(_builder))
    client = TestClient(app)
    response = client.get("/ingest")
    assert response.status_code == 200
    assert "Ingest a folder" in response.text
    assert 'name="source"' in response.text


def test_ingest_plan_then_apply(vault_and_source: tuple[Path, Path]) -> None:
    vault, source = vault_and_source
    app = create_app(vault, client_factory=lambda: _StubClient(_builder))
    client = TestClient(app)

    response = client.post(
        "/ingest", data={"source": str(source)}, follow_redirects=False
    )
    assert response.status_code == 303
    job_url = response.headers["location"]
    job_id = job_url.rsplit("/", 1)[-1]

    # Wait for planning to finish (the in-page HX-refresh loop mirrors this).
    _wait_for_phase(client, job_id, "Review ingest plan")

    # Apply with all rows selected and default suggestions.
    form_data = {
        f"source[alpha.md][selected]": "on",
        f"source[alpha.md][filename]": "alpha",
        f"source[alpha.md][title]": "Alpha",
        f"source[alpha.md][description]": "Alpha desc.",
        f"source[alpha.md][summary]": "Alpha summary.",
        f"source[alpha.md][tags]": "topic/x",
        f"source[beta.md][selected]": "on",
        f"source[beta.md][filename]": "beta",
        f"source[beta.md][title]": "Beta",
        f"source[beta.md][description]": "Beta desc.",
        f"source[beta.md][summary]": "Beta summary.",
        f"source[beta.md][tags]": "topic/x",
    }
    apply_resp = client.post(
        f"/ingest/{job_id}/apply", data=form_data, follow_redirects=False
    )
    assert apply_resp.status_code == 303

    # Wait for "done".
    _wait_for_phase(client, job_id, "Ingest complete")

    # Pages were written with the edited titles/ids.
    alpha = vault / "alpha.md"
    beta = vault / "beta.md"
    assert alpha.exists() and beta.exists()
    from llm_wiki.frontmatter import load_page

    assert load_page(alpha).metadata["title"] == "Alpha"
    assert load_page(beta).metadata["id"] == "beta"


def test_ingest_deselect_skips_apply(vault_and_source: tuple[Path, Path]) -> None:
    vault, source = vault_and_source
    app = create_app(vault, client_factory=lambda: _StubClient(_builder))
    client = TestClient(app)
    response = client.post(
        "/ingest", data={"source": str(source)}, follow_redirects=False
    )
    job_id = response.headers["location"].rsplit("/", 1)[-1]
    _wait_for_phase(client, job_id, "Review ingest plan")

    # Only alpha selected; beta is deselected (user_skipped).
    form_data = {
        "source[alpha.md][selected]": "on",
        "source[alpha.md][filename]": "alpha",
        "source[alpha.md][title]": "Alpha",
        "source[alpha.md][description]": "",
        "source[alpha.md][summary]": "",
        "source[alpha.md][tags]": "topic/x",
    }
    client.post(f"/ingest/{job_id}/apply", data=form_data, follow_redirects=False)
    _wait_for_phase(client, job_id, "Ingest complete")

    assert (vault / "alpha.md").exists()
    assert not (vault / "beta.md").exists()
