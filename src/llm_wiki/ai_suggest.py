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


# ─── Coverage auto-rater ────────────────────────────────────────────────

VALID_COVERAGE = ("low", "med", "high")
HUB_TAG = "type/hub"
STUB_TAG = "status/stub"


def build_coverage_prompt(batch: list[dict[str, Any]]) -> str:
    """One prompt for a batch of pages."""

    rows = json.dumps(batch, indent=2, ensure_ascii=False)
    return f"""For each wiki page below, rate its `coverage` — how complete the
content is — as one of `low`, `med`, or `high`.

Definitions:
- **low**: thin / skeletal. Body is mostly a stub, just a few sentences,
  a single bullet list, or only links. Anything short enough that you'd
  want the agent to come back and flesh it out.
- **med**: solid summary plus some content, but limited depth. One main
  section that gives the gist, but lacks elaboration / examples /
  alternatives / sources.
- **high**: comprehensive. Multiple sections, prose, examples or
  references, demonstrates substantive engagement with the topic.

Don't be generous. A 5-line page should usually be `low`. Length alone
isn't enough — a long page that's mostly a single dump with no
structure is still `med` at best.

Pages (each as `{{id, title, tags, preview}}`):

{rows}

Respond with ONLY a single JSON object, no prose, no fences:
{{
  "ratings": [
    {{"id": "<page-id>", "coverage": "low|med|high"}},
    ...
  ]
}}
The `ratings` array must contain exactly one entry per page in the
input, in any order, identified by `id`."""


def rate_coverage_for_pages(
    client: LLMClient,
    pages: list[dict[str, Any]],
    *,
    model: str = DEFAULT_MODEL,
    max_tokens: int = 8000,
) -> dict[str, str]:
    """Send one batch to Claude, return `{id: coverage}`."""

    if not pages:
        return {}
    prompt = build_coverage_prompt(pages)
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.content[0].text if hasattr(response, "content") else ""
    try:
        data = _extract_json_payload(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end <= start:
            return {}
        try:
            data = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            return {}
    out: dict[str, str] = {}
    for entry in data.get("ratings") or []:
        pid = str(entry.get("id") or "").strip()
        cov = str(entry.get("coverage") or "").strip().lower()
        if pid and cov in VALID_COVERAGE:
            out[pid] = cov
    return out


def rate_coverage_for_vault(
    client: LLMClient,
    vault: "Path",
    *,
    only_unknown: bool = True,
    batch_size: int = 40,
    model: str = DEFAULT_MODEL,
    on_progress: "Callable[[dict[str, Any]], None] | None" = None,
) -> dict[str, Any]:
    """Walk every canonical page and persist a `coverage` value per page.

    - Pages tagged ``type/hub`` are auto-rated `high` (complete by design).
    - Pages tagged ``status/stub`` are auto-rated `low` (placeholder).
    - The remainder are sent to the LLM in batches of `batch_size`.
    - When ``only_unknown`` is True, pages that already have a non-empty
      `coverage` field are skipped — re-running is cheap.

    Returns a summary dict suitable for the UI flash banner.
    """

    from pathlib import Path
    from typing import Callable

    from .frontmatter import load_page
    from .vault import canonical_markdown_files

    pages = list(canonical_markdown_files(Path(vault)))
    auto_high: list[Path] = []
    auto_low: list[Path] = []
    to_rate: list[tuple[Path, dict[str, Any]]] = []

    for path in pages:
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        existing = str(page.metadata.get("coverage") or "").strip().lower()
        if only_unknown and existing in VALID_COVERAGE:
            continue
        tags = [str(t) for t in (page.metadata.get("tags") or [])]
        if HUB_TAG in tags:
            auto_high.append(path)
            continue
        if STUB_TAG in tags:
            auto_low.append(path)
            continue
        body_preview = " ".join(page.body.split())[:800]
        to_rate.append(
            (
                path,
                {
                    "id": str(page.metadata.get("id") or path.stem),
                    "title": str(page.metadata.get("title") or path.stem),
                    "tags": tags[:8],
                    "preview": body_preview,
                },
            )
        )

    # Apply auto-rules first.
    written = 0
    for path in auto_high:
        page = load_page(path)
        page.metadata["coverage"] = "high"
        page.write()
        written += 1
    for path in auto_low:
        page = load_page(path)
        page.metadata["coverage"] = "low"
        page.write()
        written += 1

    # Batch-LLM the rest.
    rated = 0
    failed = 0
    by_id = {ctx["id"]: path for path, ctx in to_rate}
    for i in range(0, len(to_rate), batch_size):
        batch = [ctx for _, ctx in to_rate[i : i + batch_size]]
        if on_progress is not None:
            on_progress(
                {
                    "phase": "rating",
                    "completed": i,
                    "total": len(to_rate),
                }
            )
        try:
            ratings = rate_coverage_for_pages(client, batch, model=model)
        except Exception:  # noqa: BLE001
            failed += len(batch)
            continue
        for pid, cov in ratings.items():
            path = by_id.get(pid)
            if path is None:
                continue
            try:
                page = load_page(path)
                page.metadata["coverage"] = cov
                page.write()
                rated += 1
                written += 1
            except Exception:  # noqa: BLE001
                failed += 1

    if on_progress is not None:
        on_progress({"phase": "done", "completed": len(to_rate), "total": len(to_rate)})

    return {
        "auto_high": [str(p.relative_to(Path(vault))) for p in auto_high],
        "auto_low": [str(p.relative_to(Path(vault))) for p in auto_low],
        "llm_rated": rated,
        "llm_failed": failed,
        "skipped_already_set": len(pages) - len(auto_high) - len(auto_low) - len(to_rate),
        "pages_written": written,
        "total_pages": len(pages),
    }
