from __future__ import annotations

from pathlib import Path

import yaml
from click.testing import CliRunner
from fastapi.testclient import TestClient

from llm_wiki.cli import main
from llm_wiki.frontmatter import load_page
from llm_wiki.tags import extract_taxonomy, merge_tags, rename_tag, tag_distribution
from llm_wiki.ui import create_app


def _write_page(path: Path, *, pid: str, tags: list[str]) -> None:
    import json

    path.write_text(
        "---\n"
        f'id: "{pid}"\n'
        f'title: "{pid}"\n'
        f"tags: {json.dumps(tags)}\n"
        "---\n\n"
        f"# {pid}\n\n## Summary\nS.\n\n## Related\n",
        encoding="utf-8",
    )


def _seed(tmp_path: Path) -> Path:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    _write_page(tmp_path / "a.md", pid="a", tags=["topic/rl", "kind/concept"])
    _write_page(tmp_path / "b.md", pid="b", tags=["topic/rl", "topic/reinforcement"])
    _write_page(tmp_path / "c.md", pid="c", tags=["orphan-tag", "topic/bayes"])
    return tmp_path


def test_tag_distribution_groups_by_prefix(tmp_path: Path) -> None:
    vault = _seed(tmp_path)
    dist = tag_distribution(vault)
    assert dist["total_distinct"] == 5
    # topic/rl appears twice
    rl = dict(dist["by_prefix"]["topic"])
    assert rl["rl"] == 2
    # untyped detected
    assert any(u[0] == "orphan-tag" for u in dist["untyped"])


def test_rename_tag_rewrites_globally(tmp_path: Path) -> None:
    vault = _seed(tmp_path)
    result = rename_tag(vault, "topic/rl", "topic/reinforcement-learning")
    assert result["touched_pages"] == 2
    assert result["replaced"] == 2
    # No more occurrence of old.
    dist = tag_distribution(vault)
    assert "rl" not in [k for k, _ in dist["by_prefix"].get("topic", [])]
    assert "reinforcement-learning" in [k for k, _ in dist["by_prefix"]["topic"]]


def test_merge_tags_consolidates_synonyms(tmp_path: Path) -> None:
    vault = _seed(tmp_path)
    result = merge_tags(vault, ["topic/reinforcement"], "topic/rl")
    assert result["replaced"] == 1
    page_b = load_page(vault / "b.md")
    assert "topic/rl" in page_b.metadata["tags"]
    assert "topic/reinforcement" not in page_b.metadata["tags"]
    # No duplicate after merge.
    assert page_b.metadata["tags"].count("topic/rl") == 1


def test_extract_taxonomy_writes_yaml(tmp_path: Path) -> None:
    vault = _seed(tmp_path)
    result = extract_taxonomy(vault, min_count=1)
    written = vault / ".llm-wiki" / "taxonomy.yaml"
    assert written.exists()
    data = yaml.safe_load(written.read_text(encoding="utf-8"))
    assert "topics" in data
    assert "rl" in data["topics"]
    assert "kinds" in data and "concept" in data["kinds"]


def test_tags_ui_renders_and_renames(tmp_path: Path) -> None:
    vault = _seed(tmp_path)
    app = create_app(vault)
    client = TestClient(app)
    r = client.get("/tags")
    assert r.status_code == 200
    assert "topic/" in r.text

    # Rename via form.
    client.post(
        "/tags/rename",
        data={"old": "topic/rl", "new": "topic/reinforcement-learning"},
        follow_redirects=False,
    )
    page_a = load_page(vault / "a.md")
    assert "topic/reinforcement-learning" in page_a.metadata["tags"]


def _make_stub_factory(payload: dict) -> object:
    import json
    from types import SimpleNamespace

    class _Resp:
        def __init__(self, t: str):
            self.content = [SimpleNamespace(text=t)]

    class _Client:
        def __init__(self):
            self.calls = []
            self.messages = SimpleNamespace(create=self._create)

        def _create(self, **kw):
            self.calls.append(kw)
            return _Resp(json.dumps(payload))

    return lambda: _Client()


def test_tags_suggest_merges_renders_groups(tmp_path: Path) -> None:
    vault = _seed(tmp_path)
    factory = _make_stub_factory({
        "merges": [
            {
                "target": "rl",
                "sources": ["reinforcement"],
                "reason": "RL is shorter; reinforcement is a fragment",
            }
        ]
    })
    app = create_app(vault, client_factory=factory)
    client = TestClient(app)
    # The seeded vault has 3 topic/ tags; target=1 forces LLM consultation.
    response = client.post(
        "/tags/suggest-merges",
        data={"prefix": "topic", "target_count": "1"},
    )
    assert response.status_code == 200
    # Bulk form (one submit for every checked group).
    assert "Apply selected merges" in response.text
    assert "topic/rl" in response.text
    assert "reinforcement" in response.text


def test_tags_suggest_merges_surfaces_raw_response_when_empty(tmp_path: Path) -> None:
    """If Claude returns 0 merges, the UI must show the raw response so the
    user can debug instead of seeing a misleading 'no candidates' message."""

    vault = _seed(tmp_path)
    # Stub returns valid JSON but with an empty merges list.
    factory = _make_stub_factory({"merges": []})
    app = create_app(vault, client_factory=factory)
    client = TestClient(app)
    response = client.post(
        "/tags/suggest-merges",
        data={"prefix": "topic", "target_count": "1"},
    )
    assert response.status_code == 200
    # The fallback panel surfaces the raw response so the user can see it.
    assert "Raw response from" in response.text


def test_tags_suggest_merges_recovers_json_in_prose(tmp_path: Path) -> None:
    """When Claude wraps JSON in prose, the parser falls back to brace-search."""

    import json
    from types import SimpleNamespace

    raw_text = (
        "Here are the merges I propose:\n\n"
        + json.dumps({"merges": [{"target": "rl", "sources": ["reinforcement"], "reason": "x"}]})
        + "\n\nLet me know if you want adjustments."
    )

    class _Resp:
        content = [SimpleNamespace(text=raw_text)]

    class _Client:
        messages = SimpleNamespace(create=lambda **kw: _Resp())

    app = create_app(_seed(tmp_path), client_factory=lambda: _Client())
    client = TestClient(app)
    response = client.post(
        "/tags/suggest-merges",
        data={"prefix": "topic", "target_count": "1"},
    )
    assert response.status_code == 200
    assert "Apply selected merges" in response.text


def test_tags_apply_merges_bulk(tmp_path: Path) -> None:
    """Submitting the multi-select form applies every checked group."""

    vault = _seed(tmp_path)
    # b.md has both topic/rl and topic/reinforcement; c.md has topic/bayes.
    # We bulk-merge two groups in one submit.
    app = create_app(vault)
    client = TestClient(app)
    response = client.post(
        "/tags/apply-merges",
        data={
            "prefix": "topic",
            "merge": [
                "rl|reinforcement",
                "bayes|bayesian",  # bayesian doesn't exist; harmless no-op
            ],
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    page_b = load_page(vault / "b.md")
    assert "topic/rl" in page_b.metadata["tags"]
    assert "topic/reinforcement" not in page_b.metadata["tags"]


def test_tags_apply_merge_consolidates(tmp_path: Path) -> None:
    vault = _seed(tmp_path)
    app = create_app(vault)
    client = TestClient(app)
    response = client.post(
        "/tags/apply-merge",
        data={
            "prefix": "topic",
            "target": "rl",
            "sources": "reinforcement",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    page_b = load_page(vault / "b.md")
    assert "topic/rl" in page_b.metadata["tags"]
    assert "topic/reinforcement" not in page_b.metadata["tags"]
