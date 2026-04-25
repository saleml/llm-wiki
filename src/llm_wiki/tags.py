"""Tag-management helpers: global rename, merge, taxonomy extraction."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

from .frontmatter import load_page
from .vault import canonical_markdown_files


SLASH_OR_COLON = ("/", ":")


def tag_distribution(vault: Path) -> dict[str, Any]:
    """Return tag counts plus a grouping by typed-prefix."""

    counts: Counter[str] = Counter()
    by_prefix: defaultdict[str, Counter[str]] = defaultdict(Counter)
    untyped: Counter[str] = Counter()
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        tags = page.metadata.get("tags") or []
        if not isinstance(tags, list):
            continue
        for tag in tags:
            s = str(tag)
            counts[s] += 1
            if any(sep in s for sep in SLASH_OR_COLON):
                for sep in SLASH_OR_COLON:
                    if sep in s:
                        prefix, value = s.split(sep, 1)
                        by_prefix[prefix][value] += 1
                        break
            else:
                untyped[s] += 1
    return {
        "total_distinct": len(counts),
        "total_instances": sum(counts.values()),
        "counts": counts.most_common(),
        "by_prefix": {
            prefix: values.most_common() for prefix, values in sorted(by_prefix.items())
        },
        "untyped": untyped.most_common(),
    }


def rename_tag(vault: Path, old: str, new: str) -> dict[str, Any]:
    """Rewrite every occurrence of ``old`` as ``new`` across canonical pages."""

    if old == new:
        return {"touched": 0, "total_instances": 0}
    touched_pages = 0
    replaced = 0
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        tags = page.metadata.get("tags")
        if not isinstance(tags, list):
            continue
        changed = False
        new_tags: list[Any] = []
        seen: set[str] = set()
        for tag in tags:
            if str(tag) == old:
                replacement = new
                changed = True
                replaced += 1
            else:
                replacement = tag
            if str(replacement) in seen:
                continue
            seen.add(str(replacement))
            new_tags.append(replacement)
        if changed:
            page.metadata["tags"] = new_tags
            page.write()
            touched_pages += 1
    return {"old": old, "new": new, "touched_pages": touched_pages, "replaced": replaced}


def merge_tags(vault: Path, sources: list[str], destination: str) -> dict[str, Any]:
    """Merge every tag in ``sources`` into ``destination`` across the vault."""

    touched_pages = 0
    total_replaced = 0
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        tags = page.metadata.get("tags")
        if not isinstance(tags, list):
            continue
        new_tags: list[Any] = []
        seen: set[str] = set()
        changed = False
        for tag in tags:
            s = str(tag)
            replacement: Any
            if s in sources:
                replacement = destination
                changed = True
                total_replaced += 1
            else:
                replacement = tag
            rs = str(replacement)
            if rs in seen:
                continue
            seen.add(rs)
            new_tags.append(replacement)
        if changed:
            page.metadata["tags"] = new_tags
            page.write()
            touched_pages += 1
    return {
        "sources": sources,
        "destination": destination,
        "touched_pages": touched_pages,
        "replaced": total_replaced,
    }


def extract_taxonomy(vault: Path, *, min_count: int = 1) -> dict[str, Any]:
    """Write `<vault>/.llm-wiki/taxonomy.yaml` with the current prefix groups.

    Only values with at least ``min_count`` occurrences are included.
    """

    dist = tag_distribution(vault)
    payload: dict[str, list[str]] = {}
    for prefix, entries in dist["by_prefix"].items():
        values = [value for value, count in entries if count >= min_count]
        if not values:
            continue
        # normalize common prefix aliases
        key = prefix.lower()
        if key in ("type", "kind"):
            payload.setdefault("types", []).extend(values)
            payload.setdefault("kinds", []).extend(values)
        elif key == "topic":
            payload.setdefault("topics", []).extend(values)
        elif key == "status":
            payload.setdefault("statuses", []).extend(values)
        else:
            payload.setdefault(prefix, []).extend(values)

    # Deduplicate and sort each list
    for key, values in payload.items():
        payload[key] = sorted(set(values))

    path = vault / ".llm-wiki" / "taxonomy.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return {"taxonomy_path": str(path.relative_to(vault)), "taxonomy": payload}
