from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .frontmatter import load_page, render_markdown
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


def known_ref_set(vault: Path) -> set[str]:
    """Build the set of lowercased ids + aliases usable as wikilink targets."""

    refs: set[str] = set()
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        page_id = str(page.metadata.get("id") or "").strip()
        if page_id:
            refs.add(page_id.lower())
        aliases = page.metadata.get("aliases") or []
        if isinstance(aliases, list):
            for alias in aliases:
                refs.add(str(alias).lower())
    return refs


def find_dangling_wikilinks(vault: Path) -> list[dict[str, Any]]:
    """Return unresolved wikilinks grouped by target."""

    known = known_ref_set(vault)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for path in all_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        rel = str(path.relative_to(vault))
        for link in extract_wikilinks(page.body):
            if link.target.lower() in known:
                continue
            grouped.setdefault(link.target, []).append(
                {"path": rel, "line": link.line, "label": link.label}
            )
    return [
        {"target": target, "count": len(occs), "occurrences": occs}
        for target, occs in sorted(grouped.items())
    ]


def _stub_slug(target: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", target.lower()).strip("-")
    return slug or "stub"


def create_stub_page(
    vault: Path, target: str, stub_dir: str = "stubs"
) -> dict[str, Any]:
    """Create a stub canonical page so `[[target]]` resolves via alias."""

    slug = _stub_slug(target)
    stub_root = vault / stub_dir if stub_dir not in (".", "") else vault
    stub_path = stub_root / f"{slug}.md"
    record: dict[str, Any] = {
        "target": target,
        "stub_path": str(stub_path.relative_to(vault)),
    }
    if stub_path.exists():
        record["created"] = False
        record["reason"] = "already exists"
        return record
    stub_path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "id": slug,
        "title": target,
        "aliases": [target],
        "tags": ["status/stub"],
    }
    body = (
        f"# {target}\n\n"
        "## Summary\n"
        f"Stub created to resolve incoming wikilinks to `[[{target}]]`. "
        "Replace this body with real content when available.\n\n"
        "## Related\n"
    )
    stub_path.write_text(render_markdown(metadata, body), encoding="utf-8")
    record["created"] = True
    record["id"] = slug
    return record


def fix_dangling(
    vault: Path,
    *,
    create_stubs: bool = False,
    stub_dir: str = "stubs",
) -> dict[str, Any]:
    dangling = find_dangling_wikilinks(vault)
    created: list[dict[str, Any]] = []
    if create_stubs:
        for entry in dangling:
            created.append(create_stub_page(vault, entry["target"], stub_dir))
    return {
        "dangling": dangling,
        "dangling_count": len(dangling),
        "total_occurrences": sum(entry["count"] for entry in dangling),
        "created_stubs": created,
        "stubs_created_count": sum(1 for r in created if r.get("created")),
    }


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
