"""LLM-driven page suggestion for migration and UI workflows.

A single Anthropic call turns a raw source file's preview + any external
hints (Notion path, filename) into a structured suggestion the user (or
the UI) can review and accept. Output includes:

- filename: kebab-case slug (<60 chars)
- title: human-readable page title
- description: 1-sentence summary (<120 chars, matches Notion's ``description``)
- summary: 1-3 sentences, intended for the page's ``## Summary`` section
- tags: list of typed tags (slash form, e.g. ``topic/gflownets``)

No tag taxonomy is hardcoded. A vault may ship its own soft-guidance file
at ``.llm-wiki/taxonomy.yaml``; when present it seeds the prompt with
existing types/topics/statuses so the LLM prefers consistent vocabulary.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml


DEFAULT_MODEL = "claude-haiku-4-5-20251001"
DEFAULT_MAX_TOKENS = 500
TAXONOMY_FILE = "taxonomy.yaml"


@dataclass(frozen=True)
class TaxonomyHint:
    """Soft hints passed to the LLM to encourage consistent tag vocabulary."""

    types: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    statuses: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    persona: str = ""


@dataclass
class Suggestion:
    filename: str
    title: str
    description: str
    summary: str
    tags: list[str]
    raw_response: str = ""


def load_taxonomy(vault: Path) -> TaxonomyHint:
    """Read ``<vault>/.llm-wiki/taxonomy.yaml``; return empty hints if absent."""

    path = vault / ".llm-wiki" / TAXONOMY_FILE
    if not path.exists():
        return TaxonomyHint()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return TaxonomyHint()
    if not isinstance(data, dict):
        return TaxonomyHint()
    return TaxonomyHint(
        types=list(data.get("types") or []),
        topics=list(data.get("topics") or []),
        statuses=list(data.get("statuses") or []),
        kinds=list(data.get("kinds") or []),
        persona=str(data.get("persona") or "").strip(),
    )


class AnthropicClient(Protocol):
    """Duck-typed subset of ``anthropic.Anthropic`` we rely on."""

    messages: Any


def build_prompt(
    *,
    preview: str,
    source_path_hint: str | None,
    taxonomy: TaxonomyHint | None,
    max_preview_chars: int = 1500,
) -> str:
    """Compose the suggestion prompt. Exposed for testing and UI display."""

    taxonomy = taxonomy or TaxonomyHint()
    sections: list[str] = []
    if taxonomy.persona:
        sections.append(taxonomy.persona.strip())
    else:
        sections.append(
            "You are helping the user organize a personal knowledge base of "
            "source documents into a curated markdown wiki."
        )

    sections.append(
        "Given the source file preview below, propose structured metadata "
        "suitable for writing a canonical wiki page."
    )

    if source_path_hint:
        sections.append(f"Source path / breadcrumb:\n  {source_path_hint}")

    if any([taxonomy.types, taxonomy.topics, taxonomy.statuses, taxonomy.kinds]):
        lines = ["Existing tag vocabulary in this vault (prefer these when they fit):"]
        if taxonomy.types:
            lines.append(f"  - types: {', '.join(taxonomy.types)}")
        if taxonomy.kinds:
            lines.append(f"  - kinds: {', '.join(taxonomy.kinds)}")
        if taxonomy.topics:
            lines.append(f"  - topics: {', '.join(taxonomy.topics)}")
        if taxonomy.statuses:
            lines.append(f"  - statuses: {', '.join(taxonomy.statuses)}")
        lines.append(
            "You may invent new values when needed — keep them kebab-case."
        )
        sections.append("\n".join(lines))

    sections.append(
        "Source file content preview (first "
        f"{max_preview_chars} chars):\n---\n{preview[:max_preview_chars]}\n---"
    )

    sections.append(
        "Respond with ONLY a single JSON object (no prose, no code fences) "
        "matching this shape exactly:\n"
        "{\n"
        '  "filename": "<kebab-case slug, <60 chars>",\n'
        '  "title": "<human-readable page title>",\n'
        '  "description": "<one-sentence summary, <120 chars>",\n'
        '  "summary": "<1-3 sentences for the page\'s ## Summary section>",\n'
        '  "tags": ["topic/<slug>", "kind/<slug>", "status/<slug>"]\n'
        "}"
    )
    return "\n\n".join(sections)


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _extract_json_payload(text: str) -> dict[str, Any]:
    cleaned = _FENCE_RE.sub("", text.strip())
    return json.loads(cleaned)


def suggest_page(
    client: AnthropicClient,
    *,
    preview: str,
    source_path_hint: str | None = None,
    taxonomy: TaxonomyHint | None = None,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> Suggestion:
    """Ask Anthropic to suggest a canonical-page structure for ``preview``."""

    prompt = build_prompt(
        preview=preview,
        source_path_hint=source_path_hint,
        taxonomy=taxonomy,
    )
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.content[0].text if hasattr(response, "content") else ""
    try:
        data = _extract_json_payload(raw)
    except json.JSONDecodeError:
        return _fallback_suggestion(preview, source_path_hint, raw_response=raw)
    return Suggestion(
        filename=str(data.get("filename") or _fallback_slug(source_path_hint)),
        title=str(data.get("title") or _fallback_title(source_path_hint)),
        description=str(data.get("description") or "").strip(),
        summary=str(data.get("summary") or "").strip(),
        tags=[str(tag) for tag in (data.get("tags") or [])],
        raw_response=raw,
    )


def _fallback_suggestion(
    preview: str, source_path_hint: str | None, *, raw_response: str
) -> Suggestion:
    return Suggestion(
        filename=_fallback_slug(source_path_hint),
        title=_fallback_title(source_path_hint),
        description="(llm response was not valid JSON; needs review)",
        summary=preview.strip().splitlines()[0][:200] if preview.strip() else "",
        tags=["status/unknown"],
        raw_response=raw_response,
    )


def _fallback_slug(hint: str | None) -> str:
    if not hint:
        return "untitled"
    stem = os.path.basename(hint)
    from .notion import slugify

    return slugify(stem)


def _fallback_title(hint: str | None) -> str:
    if not hint:
        return "Untitled"
    return os.path.basename(hint).replace("-", " ").replace("_", " ").title() or "Untitled"


def has_anthropic_credentials() -> tuple[bool, str | None]:
    """Return (ok, reason) for whether a real Anthropic client can be built."""

    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False, "the `anthropic` package is not installed (pip install anthropic)"
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False, "ANTHROPIC_API_KEY is not set in the environment"
    return True, None


def build_anthropic_client() -> Any:
    """Construct a real ``anthropic.Anthropic`` client using ``ANTHROPIC_API_KEY``."""

    ok, reason = has_anthropic_credentials()
    if not ok:
        raise RuntimeError(f"Cannot build Anthropic client: {reason}.")
    import anthropic

    return anthropic.Anthropic()


def suggestion_to_dict(s: Suggestion) -> dict[str, Any]:
    return asdict(s)
