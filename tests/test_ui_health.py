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


def _stub_factory(payload: dict):
    import json
    from types import SimpleNamespace

    class _Resp:
        def __init__(self, t): self.content = [SimpleNamespace(text=t)]

    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = SimpleNamespace(create=self._create)
        def _create(self, **kw):
            self.calls.append(kw)
            return _Resp(json.dumps(payload))

    return lambda: _Client()


def test_rate_coverage_persists_per_page(tmp_path: Path) -> None:
    """Auto-rates hubs/stubs locally; LLM-rates the rest."""

    import json

    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    (tmp_path / "h.md").write_text(
        '---\nid: h\ntitle: H\ntags:\n  - "type/hub"\n---\n\n# H\n\nhub body\n',
        encoding="utf-8",
    )
    (tmp_path / "s.md").write_text(
        '---\nid: s\ntitle: S\ntags:\n  - "status/stub"\n---\n\n# S\n\nstub body\n',
        encoding="utf-8",
    )
    (tmp_path / "p.md").write_text(
        '---\nid: p\ntitle: P\ntags:\n  - "topic/x"\n---\n\n# P\n\nplain body, lots of detail.\n',
        encoding="utf-8",
    )

    factory = _stub_factory({"ratings": [{"id": "p", "coverage": "high"}]})
    app = create_app(tmp_path, client_factory=factory)
    client = TestClient(app)
    r = client.post("/health/rate-coverage", follow_redirects=False)
    assert r.status_code == 303
    job_id = r.headers["location"].rsplit("/", 1)[-1]

    # Wait for the bg job to finish (no real sleeping; the registry runs sync work in a thread).
    import time as _t
    deadline = _t.time() + 5.0
    while _t.time() < deadline:
        view = client.get(f"/health/coverage-job/{job_id}")
        if "Done." in view.text:
            break
        _t.sleep(0.1)
    else:
        raise AssertionError("coverage job never finished")

    from llm_wiki.frontmatter import load_page

    assert load_page(tmp_path / "h.md").metadata["coverage"] == "high"
    assert load_page(tmp_path / "s.md").metadata["coverage"] == "low"
    assert load_page(tmp_path / "p.md").metadata["coverage"] == "high"


def test_suggest_fixes_proposes_remediations_per_finding(tmp_path: Path) -> None:
    """Suggest-fixes should produce HealthFix entries for each error
    type a fresh vault has — including LLM-driven and deterministic ones."""

    import json

    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    # missing-metadata, missing-Summary error, untyped-tag warning,
    # unresolved-link error, invalid-coverage warning, missing-Related warn
    (tmp_path / "p.md").write_text(
        "---\n"
        "tags:\n"
        "  - 'orphan-untyped'\n"
        "coverage: 'invalid-bucket'\n"
        "---\n\n"
        "# P\n\nbody mentioning [[ghost-target]]\n",
        encoding="utf-8",
    )

    def _builder(kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "missing frontmatter" in prompt or "frontmatter fields" in prompt:
            return json.dumps(
                {"fixes": [{"path": "p.md", "id": "p", "title": "P", "tags": ["topic/test"]}]}
            )
        if "## Summary" in prompt:
            return json.dumps({"summaries": [{"path": "p.md", "summary": "An auto-generated summary."}]})
        if "untyped tag" in prompt or "typed replacement" in prompt:
            return json.dumps({"rewrites": [{"old": "orphan-untyped", "new": "topic/orphan-untyped"}]})
        return json.dumps({})

    factory = _stub_factory(None)
    # Override stub to dispatch by prompt content
    from types import SimpleNamespace
    class _Resp:
        def __init__(self, t): self.content = [SimpleNamespace(text=t)]
    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = SimpleNamespace(create=self._create)
        def _create(self, **kw):
            self.calls.append(kw)
            return _Resp(_builder(kw))
    factory = lambda: _Client()

    app = create_app(tmp_path, client_factory=factory)
    client = TestClient(app)
    r = client.post("/health/suggest-fixes", follow_redirects=False)
    assert r.status_code == 303
    job_id = r.headers["location"].rsplit("/", 1)[-1]

    import time as _t
    for _ in range(50):
        view = client.get(f"/health/fixes-job/{job_id}")
        if "Apply selected fixes" in view.text or "error" in view.text.lower():
            break
        _t.sleep(0.1)
    assert "Apply selected fixes" in view.text
    # Apply all proposed fixes
    fixes_count = view.text.count('name="fix"')
    assert fixes_count >= 3
    indexes = list(range(fixes_count))
    r2 = client.post(
        f"/health/apply-fixes/{job_id}",
        data={"fix": [str(i) for i in indexes]},
        follow_redirects=False,
    )
    assert r2.status_code == 303

    from llm_wiki.frontmatter import load_page

    page = load_page(tmp_path / "p.md")
    # Metadata was filled in
    assert page.metadata.get("id") == "p"
    assert page.metadata.get("title") == "P"
    # Coverage was reset to a valid value
    assert page.metadata.get("coverage") == "unknown"
    # Summary section now present
    assert "## Summary" in page.body and "auto-generated" in page.body


def test_rate_coverage_skips_already_rated(tmp_path: Path) -> None:
    """Pages with a coverage value already set are not re-rated."""

    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    (tmp_path / "p.md").write_text(
        '---\nid: p\ntitle: P\ntags: ["topic/x"]\ncoverage: med\n---\n\n# P\n\nbody\n',
        encoding="utf-8",
    )
    factory = _stub_factory({"ratings": []})
    app = create_app(tmp_path, client_factory=factory)
    client = TestClient(app)
    r = client.post("/health/rate-coverage", follow_redirects=False)
    job_id = r.headers["location"].rsplit("/", 1)[-1]

    import time as _t
    for _ in range(50):
        view = client.get(f"/health/coverage-job/{job_id}")
        if "Done." in view.text:
            break
        _t.sleep(0.1)

    from llm_wiki.frontmatter import load_page
    assert load_page(tmp_path / "p.md").metadata["coverage"] == "med"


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
