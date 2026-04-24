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

import csv as _csv
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote


# Notion appends a hex suffix to every exported file/folder, separated from
# the human name by a single space. Three shapes appear in the wild:
#   - 32-char hex:        "Page 2b272ea4086380f68217c321f16145ee.md"
#   - full UUID (8-4-4-4-12 with dashes):
#                          "Page 2b272ea4-0863-80f6-8217-c321f16145ee"
#   - short 4-4 hex:       "Untitled b9e7-65f7.md"
_HEX32_RE = re.compile(r" [0-9a-f]{32}")
_UUID_RE = re.compile(
    r" [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
_SHORT_HEX_RE = re.compile(r" [0-9a-f]{4}-[0-9a-f]{4}(?=\.[A-Za-z0-9]+$|$)")


def strip_notion_ids(name: str) -> str:
    """Remove Notion's appended id suffix from a file or folder name.

    Handles three export-id shapes (32-char hex, full UUID, or short 4-4
    hex), each preceded by a single space. Extensions are preserved.
    Idempotent.
    """

    cleaned = _HEX32_RE.sub("", name)
    cleaned = _UUID_RE.sub("", cleaned)
    cleaned = _SHORT_HEX_RE.sub("", cleaned)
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


# ── Page classification ─────────────────────────────────────────────────────

_NAV_LINK_RE = re.compile(r"^\s*\[[^\]]*\]\(([^)]+)\)\s*$")


@dataclass(frozen=True)
class PageClassification:
    """Result of classifying a markdown page by its nav-vs-content mix."""

    kind: str  # "pure-index" | "mixed-index" | "normal"
    content: str
    nav_ratio: float
    nav_link_count: int
    content_line_count: int


def _is_nav_link_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("["):
        return False
    match = _NAV_LINK_RE.match(stripped)
    if not match:
        return False
    url = match.group(1)
    if url.startswith(("http://", "https://", "//", "mailto:")):
        return False
    target = url.split("#", 1)[0]
    return target.endswith(".md") or target.endswith(".csv")


def classify_page(content: str, mixed_threshold: float = 0.5) -> PageClassification:
    """Classify a markdown page's content-vs-navigation mix.

    Notion exports include "index pages" that are auto-generated folders of
    nav links to child pages. They add noise to the wiki without adding
    content. Many Notion pages also mix nav links with real body content.

    Returns:
        ``pure-index`` — only nav links (and headings). Skip these during
          migration.
        ``mixed-index`` — at least ``mixed_threshold`` of non-heading lines
          are nav links, but there IS real content. ``content`` has the
          nav lines removed so the remaining text is the thing worth
          keeping.
        ``normal`` — regular page. ``content`` is unchanged.

    The same classifier is useful outside Notion (e.g. any exported
    knowledge base whose index pages mix with real notes).
    """

    stripped_lines = [line for line in content.splitlines() if line.strip()]
    non_heading = [line for line in stripped_lines if not line.lstrip().startswith("#")]

    if not non_heading:
        return PageClassification(
            kind="pure-index",
            content="",
            nav_ratio=0.0,
            nav_link_count=0,
            content_line_count=0,
        )

    nav_count = sum(1 for line in non_heading if _is_nav_link_line(line))
    content_lines = [line for line in non_heading if not _is_nav_link_line(line)]
    nav_ratio = nav_count / len(non_heading)

    if not content_lines:
        return PageClassification(
            kind="pure-index",
            content="",
            nav_ratio=nav_ratio,
            nav_link_count=nav_count,
            content_line_count=0,
        )

    if nav_ratio >= mixed_threshold:
        kept = [
            line for line in content.splitlines() if not _is_nav_link_line(line)
        ]
        return PageClassification(
            kind="mixed-index",
            content="\n".join(kept),
            nav_ratio=nav_ratio,
            nav_link_count=nav_count,
            content_line_count=len(content_lines),
        )

    return PageClassification(
        kind="normal",
        content=content,
        nav_ratio=nav_ratio,
        nav_link_count=nav_count,
        content_line_count=len(content_lines),
    )


# ── Database CSV merging ───────────────────────────────────────────────────

_ALL_SUFFIX_RE = re.compile(r"_all$", re.IGNORECASE)


def find_matching_csv(md_path: Path) -> Path | None:
    """Find the Notion-database sibling CSV for a markdown file, if any.

    Notion exports a database view as ``<Page>.md`` plus a sibling
    ``<Page>.csv`` (or ``<Page>_all.csv`` for the "all" view). The `_all`
    variant is preferred when both exist.
    """

    md_stem = strip_notion_ids(md_path.stem).lower()
    parent = md_path.parent
    if not parent.is_dir():
        return None
    all_csv: Path | None = None
    plain_csv: Path | None = None
    for entry in sorted(parent.iterdir()):
        if entry.suffix.lower() != ".csv":
            continue
        stem_cleaned = strip_notion_ids(entry.stem).lower()
        base = _ALL_SUFFIX_RE.sub("", stem_cleaned).strip()
        if base != md_stem:
            continue
        if "_all" in entry.stem.lower():
            all_csv = entry
        else:
            plain_csv = entry
    return all_csv or plain_csv


def csv_to_markdown_table(csv_path: Path) -> str:
    """Convert a CSV file into a GitHub-flavored markdown table."""

    try:
        with csv_path.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
            rows = list(_csv.reader(fh))
    except OSError as exc:
        return f"*Error reading CSV: {exc}*"
    if not rows:
        return ""
    header, *body = rows
    sep = ["---"] * len(header)
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for row in body:
        while len(row) < len(header):
            row.append("")
        escaped = [str(cell).replace("|", r"\|") for cell in row]
        lines.append("| " + " | ".join(escaped) + " |")
    return "\n".join(lines)


def attach_database_csv(content: str, md_path: Path) -> tuple[str, Path | None]:
    """Append a sibling Notion database CSV as a ``## Data`` section.

    Returns ``(new_content, csv_path_or_None)``. If no CSV sibling is found
    the content is returned unchanged.
    """

    csv_path = find_matching_csv(md_path)
    if csv_path is None:
        return content, None
    table = csv_to_markdown_table(csv_path)
    if not table:
        return content, csv_path
    body = content.rstrip()
    suffix = "\n\n## Data\n\n" + table + "\n"
    return body + suffix, csv_path


# ── Asset handling ─────────────────────────────────────────────────────────

_MEDIA_SUFFIXES = {
    # Images and video.
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".heic", ".avif",
    ".mp4", ".mov", ".webm", ".m4v",
    # Documents that Notion attaches to pages.
    ".pdf",
    ".pptx", ".ppt", ".key",
    ".xlsx", ".xls", ".numbers", ".ods",
    ".docx", ".doc", ".odt", ".rtf", ".pages",
    # Audio.
    ".mp3", ".wav", ".m4a", ".ogg",
    # Archives, occasionally attached.
    ".zip",
}
# Match ![alt](url) and [text](url) while capturing the image flag, label,
# and url separately so the rewriter can emit wikilinks for known targets.
_LINK_RE = re.compile(
    r"(!?)\[([^\]]*)\]\((?!https?://|//|mailto:|#)([^)]+)\)"
)
_SAFE_BASENAME_RE = re.compile(r"[^\w.\-]")


def _safe_asset_name(name: str) -> str:
    return _SAFE_BASENAME_RE.sub("_", name)


def inline_assets_into_vault(
    content: str,
    source_dir: Path,
    assets_dir: Path,
    file_stem: str,
    *,
    id_map: dict[Path, str] | None = None,
    csv_id_map: dict[Path, str] | None = None,
    source_root: Path | None = None,
) -> tuple[str, list[Path]]:
    """Rewrite relative links/images in ``content`` for migration into a vault.

    Two behaviors, determined by whether ``id_map`` is provided:

    1. **Asset inlining** (id_map empty/None): every ``![alt](rel)`` or
       ``[text](rel)`` whose URL resolves to a file under ``source_dir``
       is copied to ``assets_dir`` with a namespaced name
       (``<file_stem>__<safe-basename>``) and the link is rewritten to
       ``assets/<new-name>``.

    2. **Link-aware rewriting** (id_map provided): if the resolved target is a
       known source path whose destination page id is in ``id_map`` (or a
       database CSV whose sibling md is in ``csv_id_map``), emit a
       ``[[<id>|<label>]]`` wikilink instead of inlining. Media files and
       anything else still go through the asset path. ``source_root`` is
       used to permit links that cross directories while still staying
       inside the export.

    External URLs (``http(s)://``, ``//``, ``mailto:``, ``#fragment``) and
    unresolvable paths are left untouched.

    Returns ``(rewritten_content, copied_asset_paths)``.
    """

    id_map = id_map or {}
    csv_id_map = csv_id_map or {}
    copied: list[Path] = []
    source_dir_resolved = source_dir.resolve()
    boundary = (source_root or source_dir).resolve()

    def _replace(match: re.Match[str]) -> str:
        bang = match.group(1)
        label = match.group(2)
        raw_url = unquote(match.group(3))
        url_path, _, fragment = raw_url.partition("#")
        if not url_path:
            return match.group(0)
        candidate = (source_dir / url_path).resolve()
        try:
            candidate.relative_to(boundary)
        except ValueError:
            return match.group(0)

        canonical_id = id_map.get(candidate) or csv_id_map.get(candidate)
        if canonical_id and not bang:
            fragment_part = f"#{fragment}" if fragment else ""
            label_text = label.strip() or canonical_id
            if label_text == canonical_id:
                return f"[[{canonical_id}{fragment_part}]]"
            return f"[[{canonical_id}{fragment_part}|{label_text}]]"

        if not candidate.is_file():
            return match.group(0)
        new_name = f"{file_stem}__{_safe_asset_name(candidate.name)}"
        dst = assets_dir / new_name
        if not dst.exists():
            assets_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, dst)
        copied.append(dst)
        return f"{bang}[{label}](assets/{new_name})"

    new_content = _LINK_RE.sub(_replace, content)
    return new_content, copied


def collect_unreferenced_assets(
    source_root: Path,
    assets_dir: Path,
    *,
    exts: set[str] | None = None,
) -> list[dict[str, str]]:
    """Copy every media file under ``source_root`` into ``assets_dir``.

    Intended as a final sweep after :func:`inline_assets_into_vault` so that
    media files that weren't referenced inline still end up in the vault.

    Returns a list of ``{"source": <relative-src>, "dest": <relative-dst>}``
    records suitable for a migration report.
    """

    asset_exts = exts or _MEDIA_SUFFIXES
    records: list[dict[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(source_root):
        dirnames.sort()
        for filename in sorted(filenames):
            ext = Path(filename).suffix.lower()
            if ext not in asset_exts:
                continue
            src = Path(dirpath) / filename
            safe = _safe_asset_name(strip_notion_ids(filename))
            dst = unique_path(assets_dir / safe)
            assets_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            records.append(
                {
                    "source": str(src.relative_to(source_root)),
                    "dest": str(dst.relative_to(assets_dir.parent))
                    if dst.is_relative_to(assets_dir.parent)
                    else str(dst),
                }
            )
    return records
