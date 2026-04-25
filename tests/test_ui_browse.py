from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner
from fastapi.testclient import TestClient

from llm_wiki.cli import main
from llm_wiki.ui import create_app


def _vault(tmp_path: Path) -> Path:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    return tmp_path


def test_browse_returns_subfolders(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    target = tmp_path / "scratch"
    target.mkdir()
    (target / "alpha").mkdir()
    (target / "beta").mkdir()
    (target / "file.md").write_text("x", encoding="utf-8")
    (target / ".hidden").mkdir()

    client = TestClient(create_app(vault))
    response = client.get(f"/api/browse?path={target}")
    assert response.status_code == 200
    body = response.text
    # Lists alphabetic subfolders.
    assert "📁 alpha" in body
    assert "📁 beta" in body
    # Skips hidden dirs and files.
    assert ".hidden" not in body
    # "use this folder" button shows the resolved path.
    assert str(target.resolve()) in body


def test_browse_404_for_missing_path(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    client = TestClient(create_app(vault))
    response = client.get("/api/browse?path=/does/not/exist/anywhere")
    assert response.status_code == 404


def test_browse_default_lands_in_home(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    client = TestClient(create_app(vault))
    response = client.get("/api/browse")
    assert response.status_code == 200
    assert str(Path.home()) in response.text
