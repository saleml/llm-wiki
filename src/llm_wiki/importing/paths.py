"""Path-shaping primitives shared by all import paths.

Independent of any specific tool's export format. Used by the migration
pipeline and the LLM-suggestion fallbacks.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .ids import strip_notion_ids


def reconstruct_breadcrumb(
    filepath: str | os.PathLike[str],
    root: str | os.PathLike[str],
) -> str:
    """Build a ` / `-separated path of cleaned segment names from `root` to
    `filepath`. Notion-id suffixes are stripped from each segment."""

    rel = os.path.relpath(os.fspath(filepath), os.fspath(root))
    parts = rel.split(os.sep)
    return " / ".join(strip_notion_ids(part) for part in parts)


# Back-compat alias for the function's pre-rename name.
reconstruct_notion_path = reconstruct_breadcrumb


def slugify(name: str, max_len: int = 80) -> str:
    """Kebab-case slug usable as filename/id, capped at ``max_len`` chars."""

    text = name.lower()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text)
    text = text.strip("-")
    if max_len and len(text) > max_len:
        text = text[:max_len].rstrip("-")
    return text or "untitled"


def unique_path(path: str | os.PathLike[str]) -> Path:
    """Return ``path`` if it doesn't exist, else append a ``-N`` counter."""

    p = Path(path)
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    counter = 1
    while True:
        candidate = p.with_name(f"{stem}-{counter}{suffix}")
        if not candidate.exists():
            return candidate
        counter += 1
