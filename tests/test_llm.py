from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from llm_wiki.llm import (
    Suggestion,
    TaxonomyHint,
    build_prompt,
    load_taxonomy,
    suggest_page,
)


class _FakeResponse:
    def __init__(self, text: str) -> None:
        self.content = [SimpleNamespace(text=text)]


class _FakeClient:
    def __init__(self, response_text: str) -> None:
        self._response_text = response_text
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeResponse(self._response_text)


def test_build_prompt_includes_taxonomy_when_present() -> None:
    tax = TaxonomyHint(
        types=["research-idea", "reading-note"],
        topics=["gflownets", "rl"],
        statuses=["active", "archive"],
        persona="You are an ML research assistant.",
    )
    prompt = build_prompt(
        preview="A paper about X",
        source_path_hint="Research / Paper X",
        taxonomy=tax,
    )
    assert "ML research assistant" in prompt
    assert "research-idea" in prompt
    assert "gflownets" in prompt
    assert "active" in prompt
    assert "Research / Paper X" in prompt


def test_build_prompt_works_without_taxonomy() -> None:
    prompt = build_prompt(
        preview="body",
        source_path_hint=None,
        taxonomy=None,
    )
    assert "JSON" in prompt
    assert '"tags"' in prompt


def test_load_taxonomy_missing_file(tmp_path: Path) -> None:
    assert load_taxonomy(tmp_path) == TaxonomyHint()


def test_load_taxonomy_parses_expected_fields(tmp_path: Path) -> None:
    config = tmp_path / ".llm-wiki"
    config.mkdir()
    (config / "taxonomy.yaml").write_text(
        "types: [concept]\n"
        "topics: [bayesian]\n"
        "statuses: [active]\n"
        "kinds: [procedure]\n"
        "persona: |\n  hello\n",
        encoding="utf-8",
    )
    tax = load_taxonomy(tmp_path)
    assert tax.types == ["concept"]
    assert tax.topics == ["bayesian"]
    assert tax.statuses == ["active"]
    assert tax.kinds == ["procedure"]
    assert tax.persona == "hello"


def test_suggest_page_parses_plain_json() -> None:
    payload = {
        "filename": "graph-review",
        "title": "Graph Review",
        "description": "Overview of the review process.",
        "summary": "A concise summary for the page.",
        "tags": ["topic/kg", "kind/concept"],
    }
    client = _FakeClient(json.dumps(payload))
    suggestion = suggest_page(client, preview="Body", source_path_hint="kg/graph")
    assert isinstance(suggestion, Suggestion)
    assert suggestion.filename == "graph-review"
    assert suggestion.tags == ["topic/kg", "kind/concept"]


def test_suggest_page_parses_fenced_json() -> None:
    payload = {"filename": "x", "title": "X", "description": "d", "summary": "s", "tags": []}
    client = _FakeClient(f"```json\n{json.dumps(payload)}\n```")
    suggestion = suggest_page(client, preview="body")
    assert suggestion.filename == "x"


def test_suggest_page_falls_back_on_invalid_json() -> None:
    client = _FakeClient("not json at all — sorry")
    suggestion = suggest_page(client, preview="some body", source_path_hint="Foo Bar")
    assert "needs review" in suggestion.description
    assert suggestion.filename == "foo-bar"
    assert suggestion.tags == ["status/unknown"]


def test_suggest_page_forwards_model_and_max_tokens() -> None:
    payload = {"filename": "x", "title": "X", "description": "d", "summary": "s", "tags": []}
    client = _FakeClient(json.dumps(payload))
    suggest_page(client, preview="body", model="claude-haiku-x", max_tokens=123)
    assert client.calls[0]["model"] == "claude-haiku-x"
    assert client.calls[0]["max_tokens"] == 123
