"""Notion-style database CSV merging.

Notion exports a database view as ``<View>.md`` plus a sibling
``<View>.csv`` (or ``<View>_all.csv`` for the "all" view). Other tools
generally don't follow this exact pattern — this module is the most
Notion-specific piece of the import pipeline.
"""

from __future__ import annotations

import csv as _csv
import re
from pathlib import Path

from .ids import strip_notion_ids


_ALL_SUFFIX_RE = re.compile(r"_all$", re.IGNORECASE)


def find_matching_csv(md_path: Path) -> Path | None:
    """Find the Notion-database sibling CSV for a markdown file, if any.

    The `_all` variant is preferred when both exist.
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
    """Append a sibling Notion database CSV as a ``## Data`` section."""

    csv_path = find_matching_csv(md_path)
    if csv_path is None:
        return content, None
    table = csv_to_markdown_table(csv_path)
    if not table:
        return content, csv_path
    body = content.rstrip()
    suffix = "\n\n## Data\n\n" + table + "\n"
    return body + suffix, csv_path
