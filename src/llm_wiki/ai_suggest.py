"""Higher-level LLM helpers that operate over the whole vault.

The migration pipeline calls the LLM on individual sources to suggest
frontmatter for one page at a time. This module covers the operations
the user runs *after* migration: tag consolidation, folder
reorganization, content rewrites, etc. Each function takes a
client (Anthropic-compatible duck type) and the relevant vault state,
and returns structured suggestions the UI can review-then-apply.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from .llm import DEFAULT_MAX_TOKENS, DEFAULT_MODEL, _extract_json_payload


class LLMClient(Protocol):
    messages: Any


@dataclass
class TagMergeGroup:
    """One proposed consolidation of synonyms into a single target tag."""

    target: str  # the winner tag (kept)
    sources: list[str]  # tags to merge into the target (deleted, retagged)
    reason: str = ""

    @property
    def total_count(self) -> int:
        """Helper for templates."""
        return len(self.sources)


@dataclass
class OrganizeAction:
    """One proposed folder/move action."""

    kind: str  # "create-folder" | "move-tagged" | "rename-tag"
    folder: str | None = None
    tag: str | None = None
    pages: list[str] = field(default_factory=list)
    reason: str = ""


def build_tag_merge_prompt(
    *,
    prefix: str,
    tags_with_counts: list[tuple[str, int]],
    target_count: int,
) -> str:
    rows = "\n".join(f"- {prefix}/{name} ({count})" for name, count in tags_with_counts)
    return f"""You are helping organize the tag taxonomy of a personal knowledge-base wiki.

Below are all of the `{prefix}/` tags in the vault, each followed by its usage count
(number of pages tagged with it):

{rows}

The user wants to reduce the number of distinct `{prefix}/` tags down to AT MOST
{target_count}. Propose groups of synonyms / closely-related concepts to merge
into a single canonical tag.

Rules:
- Only merge tags whose meaning is clearly the same or strictly subsumed (e.g.
  `rl`, `deep-rl`, `rl-algorithms` all → `reinforcement-learning`). Don't merge
  distinct concepts.
- Pick the target as the most descriptive tag in the group, preferring spelled-out
  forms over abbreviations and the most-used tag when in doubt.
- It's fine to leave a tag alone if it has no synonyms.
- Do NOT include `{prefix}/` in any of the names you write — emit just the value
  part (e.g. `reinforcement-learning`, not `topic/reinforcement-learning`).

Respond with ONLY a JSON object, no prose, no code fences:
{{
  "merges": [
    {{
      "target": "<value>",
      "sources": ["<value>", "<value>", ...],
      "reason": "<one-sentence rationale>"
    }},
    ...
  ]
}}"""


def suggest_tag_merges(
    client: LLMClient,
    *,
    prefix: str,
    tags_with_counts: list[tuple[str, int]],
    target_count: int,
    model: str = DEFAULT_MODEL,
    max_tokens: int = 1500,
) -> list[TagMergeGroup]:
    """Call Claude for a tag-consolidation proposal."""

    if not tags_with_counts or target_count >= len(tags_with_counts):
        return []
    prompt = build_tag_merge_prompt(
        prefix=prefix,
        tags_with_counts=tags_with_counts,
        target_count=target_count,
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
        return []
    groups: list[TagMergeGroup] = []
    for entry in data.get("merges") or []:
        target = str(entry.get("target") or "").strip()
        sources = [str(s).strip() for s in entry.get("sources") or [] if s]
        if not target or not sources:
            continue
        # The LLM occasionally echoes the prefix in spite of instructions.
        target = re.sub(rf"^{re.escape(prefix)}/", "", target)
        sources = [re.sub(rf"^{re.escape(prefix)}/", "", s) for s in sources]
        sources = [s for s in sources if s and s != target]
        if not sources:
            continue
        groups.append(
            TagMergeGroup(
                target=target,
                sources=sources,
                reason=str(entry.get("reason") or "").strip(),
            )
        )
    return groups


def build_organize_prompt(
    *,
    folder_summary: dict[str, Any],
    tag_distribution: dict[str, Any],
    target_folders: int,
) -> str:
    folders = ", ".join(f"{f}({c})" for f, c in folder_summary.get("folders", []))
    top_tags: dict[str, list[tuple[str, int]]] = {}
    for prefix, entries in (tag_distribution.get("by_prefix") or {}).items():
        top_tags[prefix] = entries[:25]
    tag_lines: list[str] = []
    for prefix, entries in top_tags.items():
        tag_lines.append(
            f"- {prefix}: " + ", ".join(f"{v}({c})" for v, c in entries)
        )
    pages_sample = "\n".join(
        f"- {p['path']}: {p.get('title', p.get('id', ''))}  [tags: {','.join((p.get('tags') or [])[:5])}]"
        for p in (folder_summary.get("pages", [])[:80])
    )
    return f"""You are helping organize a personal knowledge-base vault into folders.

Current top-level folder counts (folder name → page count):
{folders or '(everything is at the vault root)'}

Tag distribution by prefix (top values per prefix, with counts):
{chr(10).join(tag_lines)}

A sample of pages with their tags:
{pages_sample}

The user wants AT MOST {target_folders} top-level folders. Propose actions to
reorganize. Use these action shapes:

- {{"kind": "create-folder", "folder": "<name>", "reason": "<why>"}}
- {{"kind": "move-tagged", "tag": "<full-prefix/value>", "folder": "<name>",
    "reason": "<why>"}}

Rules:
- Don't suggest moves into reserved folders: `_sources`, `_notes`, `assets`,
  `.llm-wiki`, `.obsidian`.
- Use existing tags as the basis for grouping (e.g. all pages with
  `topic/reinforcement-learning` go into `rl/`).
- Pick concise folder names (kebab-case).
- Don't propose redundant moves (a page is moved by at most one rule).

Respond with ONLY a JSON object, no prose:
{{
  "actions": [
    {{"kind": "create-folder", "folder": "rl", "reason": "..."}},
    {{"kind": "move-tagged", "tag": "topic/reinforcement-learning", "folder": "rl", "reason": "..."}},
    ...
  ]
}}"""


def suggest_organization(
    client: LLMClient,
    *,
    folder_summary: dict[str, Any],
    tag_distribution: dict[str, Any],
    target_folders: int,
    model: str = DEFAULT_MODEL,
    max_tokens: int = 2500,
) -> list[OrganizeAction]:
    prompt = build_organize_prompt(
        folder_summary=folder_summary,
        tag_distribution=tag_distribution,
        target_folders=target_folders,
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
        return []
    actions: list[OrganizeAction] = []
    for entry in data.get("actions") or []:
        kind = str(entry.get("kind") or "").strip()
        if kind not in ("create-folder", "move-tagged", "rename-tag"):
            continue
        actions.append(
            OrganizeAction(
                kind=kind,
                folder=str(entry.get("folder")).strip() if entry.get("folder") else None,
                tag=str(entry.get("tag")).strip() if entry.get("tag") else None,
                reason=str(entry.get("reason") or "").strip(),
            )
        )
    return actions


def serialize_merge_groups(groups: list[TagMergeGroup]) -> list[dict[str, Any]]:
    return [asdict(g) for g in groups]


def serialize_organize_actions(actions: list[OrganizeAction]) -> list[dict[str, Any]]:
    return [asdict(a) for a in actions]
