from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .frontmatter import MarkdownPage, load_page
from .markdown import ensure_section, has_section
from .vault import append_log, canonical_markdown_files


SENTENCE_RE = re.compile(r"(.+?[.!?])(?:\s|$)", re.DOTALL)
H1_RE = re.compile(r"^# (?!#)\s*(.+?)\s*$", re.MULTILINE)
ORPHAN_SUBPAGE_TAG = "type/notion-subpage"
SENTINEL_TITLES: frozenset[str] = frozenset({"", "untitled", "new page", "no title"})


def migrate_notion(
    vault: Path,
    apply_changes: bool,
    include_orphans: bool = False,
    prefix_by_folder: bool = False,
    dedupe: bool = False,
    dedupe_threshold: float = 0.9,
) -> dict[str, Any]:
    pages = canonical_markdown_files(vault)
    migrated: list[dict[str, Any]] = []
    already_clean: int = 0
    skipped_no_frontmatter: list[str] = []
    skipped_malformed: list[dict[str, str]] = []

    loaded: list[tuple[Path, MarkdownPage]] = []
    for path in pages:
        relative = str(path.relative_to(vault))
        try:
            page = load_page(path)
        except Exception as exc:  # noqa: BLE001
            skipped_malformed.append({"path": relative, "error": str(exc)})
            continue
        loaded.append((path, page))

    parent_tags: dict[str, list[Any]] = {}
    if include_orphans:
        for path, page in loaded:
            tags = page.metadata.get("tags") if page.metadata else None
            if isinstance(tags, list) and tags:
                parent_tags[path.stem] = tags

    for path, page in loaded:
        relative = str(path.relative_to(vault))
        is_orphan = not page.metadata

        relative_path = path.relative_to(vault)
        if not is_orphan:
            actions = plan_page(page, path, relative_path=relative_path, prefix_by_folder=prefix_by_folder)
        elif include_orphans:
            actions = plan_orphan_page(page, path, parent_tags, relative_path=relative_path, prefix_by_folder=prefix_by_folder)
        else:
            skipped_no_frontmatter.append(relative)
            continue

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
                f"- include_orphans: {include_orphans}",
            ],
        )

    report: dict[str, Any] = {
        "vault": str(vault),
        "dry_run": not apply_changes,
        "include_orphans": include_orphans,
        "prefix_by_folder": prefix_by_folder,
        "dedupe": dedupe,
        "total_pages": len(pages),
        "migrated_count": len(migrated),
        "already_clean_count": already_clean,
        "skipped_no_frontmatter_count": len(skipped_no_frontmatter),
        "skipped_malformed_count": len(skipped_malformed),
        "migrated": migrated,
        "skipped_no_frontmatter": skipped_no_frontmatter,
        "skipped_malformed": skipped_malformed,
    }

    if apply_changes and dedupe:
        from .review import apply_duplicate_fixes, apply_title_disambiguation

        dedupe_report = apply_duplicate_fixes(vault, threshold=dedupe_threshold)
        disambig_report = apply_title_disambiguation(vault)
        report["dedupe_report"] = {
            "threshold": dedupe_threshold,
            "deleted": dedupe_report.get("deleted", []),
            "aliased": dedupe_report.get("aliased", []),
            "disambiguated": disambig_report["disambiguated"],
        }

    return report


def plan_page(
    page: MarkdownPage,
    path: Path,
    *,
    relative_path: Path | None = None,
    prefix_by_folder: bool = False,
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []

    if not page.metadata.get("id"):
        actions.append(
            {
                "kind": "add_id",
                "value": derive_id(
                    relative_path if relative_path is not None else path,
                    prefix_by_folder=prefix_by_folder,
                ),
            }
        )

    current_title = str(page.metadata.get("title") or "").strip()
    if not current_title or current_title.lower() in SENTINEL_TITLES:
        actions.append({"kind": "add_title", "value": derive_title(page, path)})

    if not has_section(page.body, "Summary"):
        description = str(page.metadata.get("description") or "").strip()
        if description:
            actions.append({"kind": "populate_summary", "value": description})
        else:
            parent_summary = derive_subpage_parent_summary(page, path)
            if parent_summary:
                actions.append({"kind": "populate_summary", "value": parent_summary})

    return actions


def derive_subpage_parent_summary(page: MarkdownPage, path: Path) -> str | None:
    tags = page.metadata.get("tags") or []
    if ORPHAN_SUBPAGE_TAG not in [str(tag) for tag in tags]:
        return None
    if "__" not in path.stem:
        return None
    parent_slug = path.stem.split("__", 1)[0]
    return f"Sub-page of [[{parent_slug}]]."


def plan_orphan_page(
    page: MarkdownPage,
    path: Path,
    parent_tags: dict[str, list[Any]],
    *,
    relative_path: Path | None = None,
    prefix_by_folder: bool = False,
) -> list[dict[str, Any]]:
    parent_slug = path.stem.split("__", 1)[0] if "__" in path.stem else None
    inherited = list(parent_tags.get(parent_slug or "", []))

    tags: list[Any] = []
    seen: set[str] = set()
    for tag in inherited + [ORPHAN_SUBPAGE_TAG]:
        key = str(tag)
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag)

    new_id = derive_id(
        relative_path if relative_path is not None else path,
        prefix_by_folder=prefix_by_folder,
    )
    new_title = first_h1(page.body) or (
        path.stem.replace("_", " ").replace("-", " ").strip().title() or "Untitled"
    )

    return [
        {
            "kind": "set_orphan_frontmatter",
            "id": new_id,
            "title": new_title,
            "tags": tags,
            "parent": parent_slug,
        }
    ]


def apply_actions(page: MarkdownPage, actions: list[dict[str, Any]]) -> None:
    for action in actions:
        kind = action["kind"]
        if kind == "add_id":
            page.metadata["id"] = action["value"]
        elif kind == "add_title":
            page.metadata["title"] = action["value"]
        elif kind == "populate_summary":
            page.body, _ = ensure_section(page.body, "Summary", action["value"])
        elif kind == "set_orphan_frontmatter":
            page.metadata["id"] = action["id"]
            page.metadata["title"] = action["title"]
            page.metadata["tags"] = action["tags"]


def derive_id(path: Path, *, prefix_by_folder: bool = False) -> str:
    stem = path.stem.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-") or "untitled"
    if prefix_by_folder:
        parts = [p for p in path.parent.parts if p and p not in (".", "..")]
        if parts:
            folder = parts[0].lower()
            folder_slug = re.sub(r"[^a-z0-9]+", "-", folder).strip("-")
            if folder_slug:
                return f"{folder_slug}/{slug}"
    return slug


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
    value = match.group(1).strip()
    if not value or value.lower() in SENTINEL_TITLES:
        return None
    return value


def first_sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    match = SENTENCE_RE.match(text)
    if match:
        return match.group(1).strip()
    return text[:120].strip()
