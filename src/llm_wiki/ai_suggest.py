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
    current = len(tags_with_counts)
    must_drop = max(0, current - target_count)
    return f"""You are organizing the tag taxonomy of a personal knowledge-base wiki.

The vault currently has {current} distinct `{prefix}/` tags. The user wants
AT MOST {target_count} of them. That means **at least {must_drop} of these
tags must be merged into another**.

Tags (each line: `{prefix}/<name> (<count>)`):

{rows}

YOUR JOB
--------
Propose merge groups that consolidate {must_drop}+ tags. Be aggressive.
The user explicitly asked for fewer tags — conservatism here is wrong.

What counts as a valid merge:
- Exact synonyms / abbreviations: `rl`, `deep-rl`, `rl-algorithms` →
  `reinforcement-learning`.
- Strict subsumption: `bayesian-stats`, `bayesian-inference` → `bayesian`.
- Overlapping concepts the user clearly thinks of as one bucket:
  `paper-summary`, `reading-note`, `paper-notes` → `reading-notes`.
- Sibling specializations under a clear umbrella:
  `gan-training`, `gan-loss`, `gan-architecture` → `gans` (when the
  user has too many GAN-specific tags).

How to pick the target tag in a group:
- Prefer the spelled-out / human form over the abbreviation.
- Prefer the tag with the highest count when it conveys the same idea.
- Stay kebab-case.

Output rules:
- Emit ONLY the value portion of each tag (e.g. `reinforcement-learning`),
  NEVER `{prefix}/reinforcement-learning`.
- Each source appears in at most one group. Targets and sources don't overlap.
- If you genuinely cannot reach the target, propose as many merges as you
  can — don't return an empty list.

Respond with a SINGLE JSON object, no markdown, no prose, no code fences:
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


@dataclass
class MergeSuggestion:
    """The full result of a tag-merge call (groups + raw response for debugging)."""

    groups: list[TagMergeGroup]
    raw_response: str
    parse_error: str | None = None
    model: str = ""


def suggest_tag_merges(
    client: LLMClient,
    *,
    prefix: str,
    tags_with_counts: list[tuple[str, int]],
    target_count: int,
    model: str = DEFAULT_MODEL,
    max_tokens: int | None = None,
) -> MergeSuggestion:
    """Call Claude for a tag-consolidation proposal."""

    if not tags_with_counts:
        return MergeSuggestion(
            groups=[], raw_response="", parse_error="no tags under this prefix"
        )
    if target_count >= len(tags_with_counts):
        return MergeSuggestion(
            groups=[],
            raw_response="",
            parse_error=(
                f"target_count ({target_count}) is already ≥ current count "
                f"({len(tags_with_counts)}); nothing to merge"
            ),
        )

    # Scale max_tokens with input size: a large prefix (hundreds of tags)
    # may need a multi-thousand-token JSON output to express all merges.
    if max_tokens is None:
        max_tokens = max(2000, min(16000, len(tags_with_counts) * 30))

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
    except json.JSONDecodeError as exc:
        # Try to recover a JSON object embedded in surrounding prose.
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            try:
                data = json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                return MergeSuggestion(
                    groups=[],
                    raw_response=raw,
                    parse_error=f"JSON parse failed: {exc}",
                    model=model,
                )
        else:
            return MergeSuggestion(
                groups=[],
                raw_response=raw,
                parse_error=f"JSON parse failed: {exc}",
                model=model,
            )

    groups: list[TagMergeGroup] = []
    for entry in data.get("merges") or []:
        target = str(entry.get("target") or "").strip()
        sources = [str(s).strip() for s in entry.get("sources") or [] if s]
        if not target or not sources:
            continue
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
    return MergeSuggestion(groups=groups, raw_response=raw, model=model)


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
