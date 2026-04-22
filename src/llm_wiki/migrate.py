from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .frontmatter import MarkdownPage, load_page
from .markdown import ensure_section, has_section
from .vault import append_log, canonical_markdown_files


SENTENCE_RE = re.compile(r"(.+?[.!?])(?:\s|$)", re.DOTALL)
H1_RE = re.compile(r"^# (?!#)\s*(.+?)\s*$", re.MULTILINE)


def migrate_notion(vault: Path, apply_changes: bool) -> dict[str, Any]:
    pages = canonical_markdown_files(vault)
    migrated: list[dict[str, Any]] = []
    already_clean: int = 0
    skipped_no_frontmatter: list[str] = []
    skipped_malformed: list[dict[str, str]] = []

    for path in pages:
        relative = str(path.relative_to(vault))
        try:
            page = load_page(path)
        except Exception as exc:  # noqa: BLE001
            skipped_malformed.append({"path": relative, "error": str(exc)})
            continue

        if not page.has_frontmatter:
            skipped_no_frontmatter.append(relative)
            continue

        actions = plan_page(page, path)
        if not actions:
            already_clean += 1
            continue

        migrated.append({"path": relative, "actions": [a["kind"] for a in actions]})

        if apply_changes:
            apply_actions(page, actions)
            page.write()

    if apply_changes and migrated:
        append_log(
            vault,
            "migrate",
            "notion",
            lines=[
                f"- migrated: {len(migrated)} pages",
                f"- already_clean: {already_clean}",
                f"- skipped_no_frontmatter: {len(skipped_no_frontmatter)}",
                f"- skipped_malformed: {len(skipped_malformed)}",
            ],
        )

    return {
        "vault": str(vault),
        "dry_run": not apply_changes,
        "total_pages": len(pages),
        "migrated_count": len(migrated),
        "already_clean_count": already_clean,
        "skipped_no_frontmatter_count": len(skipped_no_frontmatter),
        "skipped_malformed_count": len(skipped_malformed),
        "migrated": migrated,
        "skipped_no_frontmatter": skipped_no_frontmatter,
        "skipped_malformed": skipped_malformed,
    }


def plan_page(page: MarkdownPage, path: Path) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []

    if not page.metadata.get("id"):
        actions.append({"kind": "add_id", "value": derive_id(path)})

    if not page.metadata.get("title"):
        actions.append({"kind": "add_title", "value": derive_title(page, path)})

    rewrites = plan_tag_rewrites(page.metadata.get("tags"))
    if rewrites:
        actions.append({"kind": "rewrite_tags", "value": rewrites})

    description = str(page.metadata.get("description") or "").strip()
    if description and not has_section(page.body, "Summary"):
        actions.append({"kind": "populate_summary", "value": description})

    return actions


def apply_actions(page: MarkdownPage, actions: list[dict[str, Any]]) -> None:
    for action in actions:
        kind = action["kind"]
        if kind == "add_id":
            page.metadata["id"] = action["value"]
        elif kind == "add_title":
            page.metadata["title"] = action["value"]
        elif kind == "rewrite_tags":
            rewrites: list[tuple[str, str]] = action["value"]
            mapping = dict(rewrites)
            new_tags: list[Any] = []
            for tag in page.metadata.get("tags") or []:
                s = str(tag)
                new_tags.append(mapping.get(s, tag))
            page.metadata["tags"] = new_tags
        elif kind == "populate_summary":
            page.body, _ = ensure_section(page.body, "Summary", action["value"])


def derive_id(path: Path) -> str:
    stem = path.stem.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")
    return slug or "untitled"


def derive_title(page: MarkdownPage, path: Path) -> str:
    h1 = first_h1(page.body)
    if h1:
        return h1

    description = str(page.metadata.get("description") or "").strip()
    if description:
        sentence = first_sentence(description)
        if sentence:
            return sentence

    return path.stem.replace("-", " ").replace("_", " ").strip().title() or "Untitled"


def first_h1(body: str) -> str | None:
    match = H1_RE.search(body)
    if not match:
        return None
    return match.group(1).strip() or None


def first_sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    match = SENTENCE_RE.match(text)
    if match:
        return match.group(1).strip()
    return text[:120].strip()


def plan_tag_rewrites(tags: Any) -> list[tuple[str, str]]:
    if not isinstance(tags, list):
        return []
    rewrites: list[tuple[str, str]] = []
    for tag in tags:
        s = str(tag)
        if ":" in s:
            continue
        if "/" not in s:
            continue
        new_s = s.replace("/", ":", 1)
        rewrites.append((s, new_s))
    return rewrites
