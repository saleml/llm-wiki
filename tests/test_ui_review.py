from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from llm_wiki.cli import main
from llm_wiki.frontmatter import load_page
from llm_wiki.ui import create_app


def _write(path: Path, *, pid: str, title: str, body: str, tags: list[str] | None = None) -> None:
    tags = tags or ["topic/test"]
    path.write_text(
        "---\n"
        f'id: "{pid}"\n'
        f'title: "{title}"\n'
        f"tags: {json.dumps(tags)}\n"
        "---\n\n"
        f"# {title}\n\n## Summary\n{body}\n\n## Related\n",
        encoding="utf-8",
    )


@pytest.fixture
def seeded_vault(tmp_path: Path) -> Path:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    _write(tmp_path / "page.md", pid="page", title="Paper", body="Body shared.")
    _write(
        tmp_path / "page-1.md",
        pid="page-1",
        title="Paper",
        body="Body shared.",
    )
    _write(
        tmp_path / "with-dangling.md",
        pid="with-dangling",
        title="Dangler",
        body="See [[some-missing-page]] over there.",
    )
    return tmp_path


def test_review_dashboard_renders(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    r = client.get("/review")
    assert r.status_code == 200
    assert "Dedupe near-duplicates" in r.text
    assert "Duplicate groups" in r.text


def test_review_dedupe_button_merges_pair(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    client.post("/review/dedupe", data={"threshold": "0.9"}, follow_redirects=False)
    # page-1.md is the keeper-or-deleted per sort key; one of them is gone.
    pages = sorted(p.name for p in seeded_vault.glob("page*.md"))
    assert len(pages) == 1
    keeper = load_page(seeded_vault / pages[0])
    assert any("page" in str(alias) for alias in keeper.metadata.get("aliases", []))


def test_review_dangling_create_all_stubs(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    client.post(
        "/review/dangling/fix", data={"stub_dir": "stubs"}, follow_redirects=False
    )
    stub = seeded_vault / "stubs" / "some-missing-page.md"
    assert stub.exists()
    stub_page = load_page(stub)
    assert "status/stub" in stub_page.metadata["tags"]


def test_review_dangling_stub_one(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    client.post(
        "/review/dangling/stub-one",
        data={"target": "some-missing-page", "stub_dir": "stubs"},
        follow_redirects=False,
    )
    assert (seeded_vault / "stubs" / "some-missing-page.md").exists()
