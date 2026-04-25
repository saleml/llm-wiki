from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

FRONTMATTER_DELIM = "---"
METADATA_ORDER = [
    "id",
    "title",
    "tags",
    "parent",
    "aliases",
    "updated_at",
    "source_paths",
    "source_hashes",
    "coverage",
]
LIST_FIELDS = {"tags", "aliases", "source_paths"}


@dataclass
class MarkdownPage:
    path: Path
    metadata: dict[str, Any]
    body: str
    has_frontmatter: bool

    def write(self) -> None:
        self.path.write_text(render_markdown(self.metadata, self.body), encoding="utf-8")


_LOAD_CACHE: dict[Path, tuple[int, MarkdownPage]] = {}


def load_page(path: Path) -> MarkdownPage:
    """Read + parse `path`, with an mtime-keyed cache.

    Most routes ask for the same canonical page from several analytic
    functions in one request (validate_vault, tag_distribution,
    find_duplicate_groups, etc.). Each call previously did a fresh
    file-read + YAML parse. This cache keys on `st_mtime_ns` so any
    on-disk change invalidates it automatically; ``page.write()`` bumps
    the mtime and the next read transparently re-parses.
    """

    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        cached = _LOAD_CACHE.pop(path, None)
        if cached:
            return cached[1]
        mtime = 0
    hit = _LOAD_CACHE.get(path)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    text = path.read_text(encoding="utf-8")
    metadata, body, has_frontmatter = parse_markdown(text)
    page = MarkdownPage(
        path=path, metadata=metadata, body=body, has_frontmatter=has_frontmatter
    )
    _LOAD_CACHE[path] = (mtime, page)
    return page


def clear_load_page_cache() -> None:
    """Drop every cached page (testing helper, also called on vault swap)."""

    _LOAD_CACHE.clear()


def parse_markdown(text: str) -> tuple[dict[str, Any], str, bool]:
    if not text.startswith(f"{FRONTMATTER_DELIM}\n"):
        return {}, text, False

    lines = text.splitlines(keepends=True)
    metadata_lines: list[str] = []
    end_index = None

    for index in range(1, len(lines)):
        if lines[index].strip() == FRONTMATTER_DELIM:
            end_index = index
            break
        metadata_lines.append(lines[index])

    if end_index is None:
        return {}, text, False

    metadata_text = "".join(metadata_lines)
    body = "".join(lines[end_index + 1 :]).lstrip("\n")
    loaded = yaml.safe_load(metadata_text) or {}
    if not isinstance(loaded, dict):
        raise ValueError("Frontmatter must be a YAML mapping.")
    return loaded, body, True


def render_markdown(metadata: dict[str, Any], body: str) -> str:
    ordered = order_metadata(metadata)
    yaml_text = yaml.safe_dump(
        ordered,
        allow_unicode=False,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    body = body.lstrip("\n").rstrip()
    return f"{FRONTMATTER_DELIM}\n{yaml_text}\n{FRONTMATTER_DELIM}\n\n{body}\n"


def order_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    ordered: dict[str, Any] = {}
    for key in METADATA_ORDER:
        if key in metadata:
            ordered[key] = metadata[key]
    for key in sorted(metadata):
        if key not in ordered:
            ordered[key] = metadata[key]
    return ordered


def normalize_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        items = value
    else:
        items = [value]
    normalized: list[Any] = []
    seen: set[str] = set()
    for item in items:
        marker = repr(item)
        if marker in seen:
            continue
        normalized.append(item)
        seen.add(marker)
    return normalized


def set_field(page: MarkdownPage, field: str, raw_value: str) -> Any:
    value = yaml.safe_load(raw_value)
    page.metadata[field] = value
    return value


def add_field_value(page: MarkdownPage, field: str, raw_value: str) -> list[Any]:
    value = yaml.safe_load(raw_value)
    current = normalize_list(page.metadata.get(field))
    current.extend(normalize_list(value))
    deduped = normalize_list(current)
    page.metadata[field] = deduped
    return deduped


def ensure_required_metadata(metadata: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for field in ("id", "title", "tags"):
        if field not in metadata or metadata[field] in (None, "", []):
            missing.append(field)
    return missing


def normalize_metadata(page: MarkdownPage) -> list[str]:
    changes: list[str] = []
    for field in LIST_FIELDS:
        if field in page.metadata:
            normalized = normalize_list(page.metadata[field])
            if normalized != page.metadata[field]:
                page.metadata[field] = normalized
                changes.append(f"normalized:{field}")
    tags = page.metadata.get("tags")
    if isinstance(tags, list):
        sorted_tags = sorted(tags)
        if sorted_tags != tags:
            page.metadata["tags"] = sorted_tags
            changes.append("sorted:tags")
    return changes
