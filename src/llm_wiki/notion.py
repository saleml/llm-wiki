"""Helpers for dealing with raw Notion "Markdown & CSV" exports.

Notion's export shape:

- File/folder names end with a 32-character lowercase hex id (or a full UUID)
  separated from the human-readable name by a single space.
- Subpages are exported into a same-named folder next to the parent page's
  `.md` file, so the nested hierarchy is encoded as directories.
- Database views export as a `<page>.md` plus a sibling `<page>.csv` (often
  `<page>_all.csv` for the "all" view).
- Images and attachments live in per-page subfolders, referenced by relative
  paths in the markdown with URL-encoded filenames.

This module exposes small, independently-testable utilities that the
migration command uses to normalize that shape into an llm-wiki vault.
"""

from __future__ import annotations

import os
import re
from pathlib import Path


# Notion appends ' <32-hex>' (no dashes) OR ' <uuid>' (dashed) to every file
# and folder name on export. Both forms appear even within the same export.
_HEX32_RE = re.compile(r" [0-9a-f]{32}")
_UUID_RE = re.compile(
    r" [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)


def strip_notion_ids(name: str) -> str:
    """Remove Notion's appended id suffix from a file or folder name.

    The id is a 32-char hex string or a dashed UUID, preceded by a single
    space. The extension (if any) is preserved. Idempotent — calling it on
    an already-clean name is a no-op.
    """

    cleaned = _HEX32_RE.sub("", name)
    cleaned = _UUID_RE.sub("", cleaned)
    return cleaned.strip()


def reconstruct_notion_path(filepath: str | os.PathLike[str], root: str | os.PathLike[str]) -> str:
    """Recover the original Notion breadcrumb (` / `-separated) for a file.

    Strips ids from each path segment so the result reads as a human-friendly
    navigation path such as ``Private & Shared / Research / Graph Review``.
    """

    rel = os.path.relpath(os.fspath(filepath), os.fspath(root))
    parts = rel.split(os.sep)
    return " / ".join(strip_notion_ids(part) for part in parts)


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
