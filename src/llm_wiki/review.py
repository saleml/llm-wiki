from __future__ import annotations

import difflib
import re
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


def _normalized_body(body: str) -> str:
    return " ".join(body.split()).lower()


def _keeper_sort_key(path: Path) -> tuple[int, int, str]:
    """Prefer pages without a `-N` suffix; break ties by shorter stem then lex."""
    stem = path.stem
    match = re.search(r"-(\d+)$", stem)
    return (
        1 if match else 0,
        int(match.group(1)) if match else 0,
        len(stem),
    )


def find_duplicate_groups(vault: Path, threshold: float = 0.9) -> dict[str, Any]:
    """Group canonical pages by title and score pairwise body similarity."""

    groups: list[dict[str, Any]] = []
    buckets: defaultdict[str, list[tuple[Path, Any]]] = defaultdict(list)
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        title = str(page.metadata.get("title") or "").strip().lower()
        if title:
            buckets[title].append((path, page))

    for title_lower, members in buckets.items():
        if len(members) < 2:
            continue
        members_sorted = sorted(members, key=lambda pp: _keeper_sort_key(pp[0]))
        pairs: list[dict[str, Any]] = []
        max_ratio = 0.0
        for i in range(len(members_sorted)):
            for j in range(i + 1, len(members_sorted)):
                a_path, a_page = members_sorted[i]
                b_path, b_page = members_sorted[j]
                ratio = difflib.SequenceMatcher(
                    None, _normalized_body(a_page.body), _normalized_body(b_page.body)
                ).ratio()
                max_ratio = max(max_ratio, ratio)
                pairs.append(
                    {
                        "a": str(a_path.relative_to(vault)),
                        "b": str(b_path.relative_to(vault)),
                        "similarity": round(ratio, 3),
                        "is_duplicate": ratio >= threshold,
                    }
                )
        groups.append(
            {
                "title": members_sorted[0][1].metadata.get("title"),
                "members": [str(p.relative_to(vault)) for p, _ in members_sorted],
                "max_similarity": round(max_ratio, 3),
                "pairs": pairs,
            }
        )
    groups.sort(key=lambda g: -g["max_similarity"])
    return {"groups": groups, "threshold": threshold}


def apply_duplicate_fixes(
    vault: Path, threshold: float = 0.9
) -> dict[str, Any]:
    """For each duplicate group, delete near-dup members and alias their ids."""

    report = find_duplicate_groups(vault, threshold)
    deleted: list[dict[str, Any]] = []
    aliased: list[dict[str, Any]] = []
    for group in report["groups"]:
        if group["max_similarity"] < threshold:
            continue
        member_paths = [vault / member for member in group["members"]]
        keeper_path = member_paths[0]
        keeper_page = load_page(keeper_path)
        keeper_aliases = keeper_page.metadata.get("aliases") or []
        if not isinstance(keeper_aliases, list):
            keeper_aliases = [keeper_aliases]
        keeper_normalized = _normalized_body(keeper_page.body)
        dirty = False
        for other_path in member_paths[1:]:
            other_page = load_page(other_path)
            ratio = difflib.SequenceMatcher(
                None, keeper_normalized, _normalized_body(other_page.body)
            ).ratio()
            if ratio < threshold:
                continue
            other_id = str(other_page.metadata.get("id") or "").strip()
            if other_id and other_id not in [str(a) for a in keeper_aliases]:
                keeper_aliases.append(other_id)
                aliased.append(
                    {
                        "keeper": str(keeper_path.relative_to(vault)),
                        "alias": other_id,
                    }
                )
                dirty = True
            other_path.unlink()
            deleted.append(
                {
                    "path": str(other_path.relative_to(vault)),
                    "keeper": str(keeper_path.relative_to(vault)),
                    "similarity": round(ratio, 3),
                }
            )
        if dirty:
            keeper_page.metadata["aliases"] = keeper_aliases
            keeper_page.write()
    report.update({"deleted": deleted, "aliased": aliased})
    return report


def apply_title_disambiguation(vault: Path) -> dict[str, Any]:
    """Append a filename- or parent-derived suffix to titles that collide.

    For pages tagged `type/notion-subpage` with a `<parent>__...` filename,
    the suffix is ` — <parent-slug>`. For everything else, the suffix is
    the filename stem in parentheses.
    """

    buckets: defaultdict[str, list[tuple[Path, Any]]] = defaultdict(list)
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        title = str(page.metadata.get("title") or "").strip()
        if title:
            buckets[title.lower()].append((path, page))

    touched: list[dict[str, Any]] = []
    for title_lower, members in buckets.items():
        if len(members) < 2:
            continue
        for path, page in members:
            tags = [str(tag) for tag in (page.metadata.get("tags") or [])]
            current = str(page.metadata.get("title") or "").strip()
            if "type/notion-subpage" in tags and "__" in path.stem:
                suffix = f" — {path.stem.split('__', 1)[0]}"
            else:
                suffix = f" ({path.stem})"
            if suffix in current:
                continue
            new_title = current + suffix
            page.metadata["title"] = new_title
            page.write()
            touched.append(
                {"path": str(path.relative_to(vault)), "new_title": new_title}
            )
    return {"disambiguated": touched}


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
