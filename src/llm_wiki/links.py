from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .frontmatter import load_page
from .markdown import append_to_section
from .vault import all_markdown_files, canonical_markdown_files

WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#([^\]|]+))?(?:\|([^\]]+))?\]\]")
FENCE_RE = re.compile(r"^(\s*)(```+|~~~+)")
INLINE_CODE_RE = re.compile(r"(`+)(?!`).+?\1")


@dataclass
class WikiLink:
    target: str
    anchor: str | None
    label: str | None
    raw: str
    line: int


def extract_wikilinks(text: str) -> list[WikiLink]:
    links: list[WikiLink] = []
    in_fence = False
    fence_marker: str | None = None
    for line_number, line in enumerate(text.splitlines(), start=1):
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(2)
            if not in_fence:
                in_fence = True
                fence_marker = marker[:3]
            elif marker.startswith(fence_marker or ""):
                in_fence = False
                fence_marker = None
            continue
        if in_fence:
            continue
        scanned = INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), line)
        for match in WIKILINK_RE.finditer(scanned):
            links.append(
                WikiLink(
                    target=match.group(1).strip(),
                    anchor=match.group(2).strip() if match.group(2) else None,
                    label=match.group(3).strip() if match.group(3) else None,
                    raw=match.group(0),
                    line=line_number,
                )
            )
    return links


def resolve_page(vault: Path, token: str) -> dict[str, Any]:
    token_lower = token.lower()
    matches: list[dict[str, Any]] = []
    for path in canonical_markdown_files(vault):
        page = load_page(path)
        page_id = str(page.metadata.get("id", "")).strip()
        aliases = page.metadata.get("aliases") or []
        if page_id == token or page_id.lower() == token_lower:
            matches.append(
                {
                    "path": str(path),
                    "id": page_id,
                    "title": page.metadata.get("title"),
                    "match": "id",
                }
            )
            continue
        for alias in aliases if isinstance(aliases, list) else [aliases]:
            if str(alias).lower() == token_lower:
                matches.append(
                    {
                        "path": str(path),
                        "id": page_id,
                        "title": page.metadata.get("title"),
                        "match": "alias",
                        "alias": alias,
                    }
                )
                break
    if not matches:
        raise LookupError(f"No page matched '{token}'.")
    if len(matches) > 1:
        raise LookupError(f"Ambiguous page token '{token}'.")
    return matches[0]


def backlinks(vault: Path, target_id: str) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for path in all_markdown_files(vault):
        page = load_page(path)
        file_links = [link for link in extract_wikilinks(page.body) if link.target == target_id]
        if not file_links:
            continue
        matches.append(
            {
                "path": str(path),
                "count": len(file_links),
                "lines": [link.line for link in file_links],
            }
        )
    return matches


def add_related_link(vault: Path, path: Path, target_id: str, label: str | None = None, note: str | None = None) -> dict[str, Any]:
    page = load_page(path)
    resolved = resolve_page(vault, target_id)
    canonical_id = resolved["id"]
    wikilink = f"[[{canonical_id}"
    if label:
        wikilink += f"|{label}"
    wikilink += "]]"
    bullet = f"- {wikilink}"
    if note:
        bullet += f" - {note}"
    updated_body, changed = append_to_section(page.body, "Related", bullet)
    if changed:
        page.body = updated_body
        page.write()
    return {"path": str(path), "changed": changed, "entry": bullet, "target_id": canonical_id}


def link_graph(vault: Path) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    id_by_path: dict[Path, str] = {}
    for path in canonical_markdown_files(vault):
        page = load_page(path)
        page_id = str(page.metadata.get("id", "")).strip()
        if page_id:
            id_by_path[path] = page_id
            graph.setdefault(page_id, set())
    for path, page_id in id_by_path.items():
        page = load_page(path)
        for link in extract_wikilinks(page.body):
            if link.target in graph:
                graph[page_id].add(link.target)
    return graph
