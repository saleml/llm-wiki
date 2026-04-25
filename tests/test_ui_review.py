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


def test_review_dedupe_preview_renders_checklist(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    response = client.post("/review/dedupe-preview", data={"threshold": "0.9"})
    assert response.status_code == 200
    assert "Apply selected merges" in response.text
    # Each member is rendered with the page-hover link.
    assert 'class="page-hover' in response.text
    assert 'data-page-path="page.md"' in response.text


def test_review_dedupe_apply_runs_only_selected_groups(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    # Submit with the duplicate-title group's lower-cased title.
    response = client.post(
        "/review/dedupe-apply",
        data={"group": ["paper"]},
        follow_redirects=False,
    )
    assert response.status_code == 303
    pages = sorted(p.name for p in seeded_vault.glob("page*.md"))
    assert len(pages) == 1


def test_review_dedupe_apply_skips_unselected(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    # Submit with NO groups selected → no mutation.
    response = client.post(
        "/review/dedupe-apply",
        data={"group": []},
        follow_redirects=False,
    )
    assert response.status_code == 303
    # Both pages remain.
    pages = sorted(p.name for p in seeded_vault.glob("page*.md"))
    assert len(pages) == 2


def test_page_preview_endpoint(seeded_vault: Path) -> None:
    client = TestClient(create_app(seeded_vault))
    r = client.get("/api/page-preview?path=page.md")
    assert r.status_code == 200
    assert "Paper" in r.text  # title from frontmatter
    r = client.get("/api/page-preview?path=does-not-exist.md")
    assert r.status_code == 200
    assert "not found" in r.text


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


def test_review_structural_apply_renders_friendly_error_when_no_git(
    seeded_vault: Path,
) -> None:
    # seeded_vault is NOT a git repo; structural --apply must be blocked
    # with a 503 + friendly page rather than crashing the server.
    client = TestClient(create_app(seeded_vault))
    response = client.post(
        "/review/structural", data={"mode": "apply"}, follow_redirects=False
    )
    assert response.status_code == 503
    assert "git repository" in response.text


def test_review_git_init_makes_vault_a_repo(seeded_vault: Path) -> None:
    import subprocess

    client = TestClient(create_app(seeded_vault))
    response = client.post("/review/git-init", follow_redirects=False)
    assert response.status_code == 303
    assert (seeded_vault / ".git").exists()
    log = subprocess.run(
        ["git", "-C", str(seeded_vault), "log", "--oneline"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "initial vault snapshot" in log.stdout
