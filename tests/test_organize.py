from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from llm_wiki.cli import main
from llm_wiki.organize import (
    create_folder,
    folder_summary,
    move_by_tag,
    move_pages,
)
from llm_wiki.ui import create_app


def _write(path: Path, *, pid: str, tags: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\n"
        f'id: "{pid}"\n'
        f'title: "{pid}"\n'
        f"tags: {json.dumps(tags)}\n"
        "---\n\n"
        f"# {pid}\n\n## Summary\nS.\n\n## Related\n",
        encoding="utf-8",
    )


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    _write(tmp_path / "a.md", pid="a", tags=["topic/rl"])
    _write(tmp_path / "b.md", pid="b", tags=["topic/rl"])
    _write(tmp_path / "other.md", pid="other", tags=["topic/bayes"])
    return tmp_path


def test_folder_summary_counts_per_folder(vault: Path) -> None:
    summary = folder_summary(vault)
    folders = dict(summary["folders"])
    assert folders["."] == 3


def test_move_pages_places_files(vault: Path) -> None:
    res = move_pages(vault, ["a.md", "b.md"], "rl")
    assert res["moved"] == 2
    assert (vault / "rl" / "a.md").exists()
    assert (vault / "rl" / "b.md").exists()


def test_move_by_tag(vault: Path) -> None:
    res = move_by_tag(vault, "topic/rl", "rl-folder")
    assert res["moved"] == 2
    assert (vault / "rl-folder" / "a.md").exists()
    assert (vault / "rl-folder" / "b.md").exists()
    assert (vault / "other.md").exists()  # untouched


def test_move_refuses_reserved_dirs(vault: Path) -> None:
    res = move_pages(vault, ["a.md"], "_sources/ingest")
    assert res["moved"] == 0
    assert res["results"][0]["ok"] is False


def test_create_folder_refuses_reserved_names(vault: Path) -> None:
    assert create_folder(vault, "_sources")["ok"] is False
    assert create_folder(vault, "index.md")["ok"] is False
    assert create_folder(vault, "ok/deep/nested")["ok"] is True
    assert (vault / "ok" / "deep" / "nested").is_dir()


def test_organize_ui_renders(vault: Path) -> None:
    client = TestClient(create_app(vault))
    r = client.get("/organize")
    assert r.status_code == 200
    assert "Canonical pages" in r.text


def test_organize_ui_move_by_tag_posts(vault: Path) -> None:
    client = TestClient(create_app(vault))
    r = client.post(
        "/organize/move-by-tag",
        data={"tag": "topic/rl", "dst_folder": "rl"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert (vault / "rl" / "a.md").exists()
    assert (vault / "rl" / "b.md").exists()
