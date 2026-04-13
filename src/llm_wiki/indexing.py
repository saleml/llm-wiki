from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .frontmatter import ensure_required_metadata, load_page
from .links import extract_wikilinks, link_graph
from .markdown import has_section
from .vault import RESERVED_DIRS, canonical_markdown_files


def inspect_vault(vault: Path) -> dict[str, Any]:
    pages = canonical_markdown_files(vault)
    tag_counter: Counter[str] = Counter()
    category_counts: Counter[str] = Counter()
    missing: list[dict[str, Any]] = []

    for path in pages:
        page = load_page(path)
        relative = path.relative_to(vault)
        category = relative.parts[0] if len(relative.parts) > 1 else "."
        category_counts[category] += 1
        tags = page.metadata.get("tags") or []
        if isinstance(tags, list):
            tag_counter.update(str(tag) for tag in tags)
        required = ensure_required_metadata(page.metadata)
        missing_sections: list[str] = []
        if not has_section(page.body, "Summary"):
            missing_sections.append("Summary")
        if required or missing_sections:
            missing.append(
                {
                    "path": str(relative),
                    "missing_metadata": required,
                    "missing_sections": missing_sections,
                }
            )

    graph = link_graph(vault)
    inbound: Counter[str] = Counter()
    for targets in graph.values():
        inbound.update(targets)

    page_index: dict[str, dict[str, Any]] = {}
    for path in pages:
        page = load_page(path)
        page_id = page.metadata.get("id")
        if page_id:
            page_index[str(page_id)] = {
                "path": str(path.relative_to(vault)),
                "title": page.metadata.get("title"),
            }

    hubs: list[dict[str, Any]] = []
    for page_id, details in page_index.items():
        outbound = len(graph.get(page_id, set()))
        degree = inbound[page_id] + outbound
        hubs.append(
            {
                "id": page_id,
                "path": details["path"],
                "title": details["title"],
                "inbound": inbound[page_id],
                "outbound": outbound,
                "degree": degree,
            }
        )
    hubs.sort(key=lambda item: (-item["degree"], item["id"]))

    tree = build_tree(vault)
    return {
        "vault": str(vault),
        "canonical_page_count": len(pages),
        "categories": [{"path": key, "page_count": category_counts[key]} for key in sorted(category_counts)],
        "tags": [{"tag": tag, "count": count} for tag, count in sorted(tag_counter.items())],
        "likely_hubs": hubs[:10],
        "missing_requirements": missing,
        "semantic_tree": tree,
    }


def build_tree(vault: Path) -> list[dict[str, Any]]:
    def walk(path: Path) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for child in sorted(path.iterdir(), key=lambda item: item.name):
            if child.name.startswith("."):
                continue
            if child.name in RESERVED_DIRS:
                continue
            if child.is_dir():
                entries.append(
                    {
                        "type": "dir",
                        "name": child.name,
                        "children": walk(child),
                    }
                )
            elif child.suffix == ".md" and child.name not in {"index.md", "log.md"}:
                entries.append({"type": "file", "name": child.name})
        return entries

    return walk(vault)
