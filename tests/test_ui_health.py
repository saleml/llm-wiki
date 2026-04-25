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


def test_health_renders_quick_fix_links(vault: Path) -> None:
    """Each finding type should have a quick-fix link/button on the page."""

    # Plant a page with an unresolved wikilink so the finding shows up.
    (vault / "with-dangling.md").write_text(
        "---\n"
        'id: "with-dangling"\n'
        'title: "Dangler"\n'
        'tags: ["topic/test"]\n'
        "---\n\n# Dangler\n\n## Summary\nS.\n\n## Related\n\nSee [[ghost-page]].\n",
        encoding="utf-8",
    )
    client = TestClient(create_app(vault))
    r = client.get("/health")
    assert r.status_code == 200
    # Quick-fix links are present in the finding-summary table.
    assert "Open Review" in r.text or "Fix all dangling" in r.text


def test_health_fix_all_dangling_creates_stubs(vault: Path) -> None:
    (vault / "with-dangling.md").write_text(
        "---\n"
        'id: "with-dangling"\n'
        'title: "Dangler"\n'
        'tags: ["topic/test"]\n'
        "---\n\n# Dangler\n\n## Summary\n[[ghost-page]]\n\n## Related\n",
        encoding="utf-8",
    )
    client = TestClient(create_app(vault))
    r = client.post("/health/fix-all-dangling", follow_redirects=False)
    assert r.status_code == 303
    assert (vault / "stubs" / "ghost-page.md").exists()


def test_health_mark_stale_sets_coverage_low(tmp_path: Path) -> None:
    import json

    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    # Seed an ingest source + a page with source_hashes that don't match disk.
    (tmp_path / "_sources").mkdir(exist_ok=True)
    src_file = tmp_path / "_sources" / "x.md"
    src_file.write_text("modified content", encoding="utf-8")
    page = tmp_path / "p.md"
    page.write_text(
        "---\n"
        'id: "p"\n'
        'title: "P"\n'
        'tags: ["topic/test"]\n'
        'source_paths:\n  - "_sources/x.md"\n'
        'source_hashes:\n  "_sources/x.md": "0000000000000000000000000000000000000000000000000000000000000000"\n'
        "---\n\n# P\n\n## Summary\nS.\n\n## Related\n",
        encoding="utf-8",
    )
    client = TestClient(create_app(tmp_path))
    r = client.post("/health/mark-stale-as-low", follow_redirects=False)
    assert r.status_code == 303
    from llm_wiki.frontmatter import load_page

    assert load_page(page).metadata.get("coverage") == "low"
