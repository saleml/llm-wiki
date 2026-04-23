from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .frontmatter import ensure_required_metadata, load_page, normalize_metadata
from .gitops import checkpoint, is_git_repo
from .indexing import inspect_vault
from .links import extract_wikilinks
from .markdown import (
    append_to_section,
    ensure_section,
    ensure_title_heading,
    find_section,
    has_section,
    intro_paragraph_after_h1,
    remove_intro_paragraph_after_h1,
)
from .validation import validate_vault
from .vault import append_log, canonical_markdown_files


@dataclass
class ReviewAction:
    path: str
    action: str
    detail: str


def run_review(
    vault: Path,
    apply_changes: bool,
    dry_run: bool = False,
) -> dict[str, Any]:
    validation = validate_vault(vault)
    inspection = inspect_vault(vault)
    recommendations = build_recommendations(vault)

    report: dict[str, Any] = {
        "validation": validation,
        "inspection": inspection,
        "recommendations": recommendations,
        "applied_actions": [],
        "git": {},
        "index_refresh_recommended": True,
    }

    if dry_run:
        planned = apply_review_fixes(vault, dry_run=True)
        report["dry_run"] = True
        report["would_apply_actions"] = [action.__dict__ for action in planned]
        return report

    if not apply_changes:
        return report

    if not is_git_repo(vault):
        raise RuntimeError("Deep review requires the vault to be a git repository.")

    pre_commit = checkpoint(vault, "chore(review): checkpoint before llm-wiki review")
    report["git"]["pre_review_commit"] = pre_commit

    actions = apply_review_fixes(vault)
    report["applied_actions"] = [action.__dict__ for action in actions]

    append_log(
        vault,
        "review",
        "deep-review",
        lines=[f"- applied_actions: {len(actions)}", "- index_refresh_recommended: true"],
    )
    post_commit = checkpoint(vault, "chore(review): checkpoint after llm-wiki review")
    report["git"]["post_review_commit"] = post_commit
    report["validation_after"] = validate_vault(vault)
    report["inspection_after"] = inspect_vault(vault)
    return report


def apply_review_fixes(vault: Path, dry_run: bool = False) -> list[ReviewAction]:
    pages = canonical_markdown_files(vault)
    loaded = [(path, load_page(path)) for path in pages]

    metadata_by_id: dict[str, dict[str, Any]] = {}
    path_by_id: dict[str, Path] = {}
    for path, page in loaded:
        page_id = str(page.metadata.get("id", "")).strip()
        if page_id:
            metadata_by_id[page_id] = page.metadata
            path_by_id[page_id] = path

    topic_tags_by_id = {
        page_id: {
            tag
            for tag in (metadata.get("tags") or [])
            if str(tag).startswith(("topic:", "topic/"))
        }
        for page_id, metadata in metadata_by_id.items()
    }

    actions: list[ReviewAction] = []
    for path, page in loaded:
        changed = False
        page_actions: list[ReviewAction] = []
        relative = str(path.relative_to(vault))

        for change in normalize_metadata(page):
            page_actions.append(ReviewAction(relative, change, "normalized frontmatter"))
            changed = True

        title = str(page.metadata.get("title", "")).strip()
        if title:
            updated_body, h1_changed = ensure_title_heading(page.body, title)
            if h1_changed:
                page.body = updated_body
                changed = True
                page_actions.append(ReviewAction(relative, "sync_h1", title))

        if not has_section(page.body, "Summary"):
            intro = intro_paragraph_after_h1(page.body)
            if intro:
                page.body = remove_intro_paragraph_after_h1(page.body)
                page.body, _ = ensure_section(page.body, "Summary", intro)
                changed = True
                page_actions.append(ReviewAction(relative, "promote_intro_to_summary", intro[:80]))

        page.body, related_added = ensure_section(page.body, "Related")
        if related_added:
            changed = True
            page_actions.append(ReviewAction(relative, "ensure_related_section", "added missing Related section"))

        source_paths = page.metadata.get("source_paths") or []
        if source_paths and not has_section(page.body, "Sources"):
            content = "\n".join(f"- {entry}" for entry in source_paths)
            page.body, _ = ensure_section(page.body, "Sources", content)
            changed = True
            page_actions.append(ReviewAction(relative, "ensure_sources_section", "added Sources section"))

        page_id = str(page.metadata.get("id", "")).strip()
        if page_id:
            existing_targets = {link.target for link in extract_wikilinks(page.body)}
            scored: list[tuple[int, str]] = []
            for candidate_id, candidate_tags in topic_tags_by_id.items():
                if candidate_id == page_id or candidate_id in existing_targets:
                    continue
                shared = len(topic_tags_by_id.get(page_id, set()) & candidate_tags)
                if shared:
                    scored.append((shared, candidate_id))
            scored.sort(key=lambda item: (-item[0], item[1]))
            for _, candidate_id in scored[:3]:
                candidate_title = metadata_by_id[candidate_id].get("title") or candidate_id
                updated, inserted = append_to_section(page.body, "Related", f"- [[{candidate_id}|{candidate_title}]]")
                if inserted:
                    page.body = updated
                    changed = True
                    page_actions.append(ReviewAction(relative, "add_related_candidate", candidate_id))

        if changed:
            if not dry_run:
                page.write()
            actions.extend(page_actions)

    return actions


def build_recommendations(vault: Path) -> list[dict[str, Any]]:
    pages = canonical_markdown_files(vault)
    titles: defaultdict[str, list[str]] = defaultdict(list)
    topic_map: defaultdict[str, list[str]] = defaultdict(list)

    for path in pages:
        page = load_page(path)
        title = str(page.metadata.get("title", "")).strip()
        if title:
            titles[title.lower()].append(str(path.relative_to(vault)))
        for tag in page.metadata.get("tags") or []:
            if str(tag).startswith("topic:"):
                topic_map[str(tag)].append(str(path.relative_to(vault)))

    recommendations: list[dict[str, Any]] = []
    for title, members in sorted(titles.items()):
        if len(members) > 1:
            recommendations.append({"type": "merge_candidate", "title": title, "paths": members})
    for topic, members in sorted(topic_map.items()):
        if len(members) > 4:
            recommendations.append({"type": "hub_candidate", "topic": topic, "paths": members})
    return recommendations
