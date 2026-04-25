"""Generic page-shape classification.

Inspired by Notion's auto-generated index pages but useful for any
markdown corpus with hierarchy-anchor pages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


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
    """Classify a markdown page's content-vs-navigation mix."""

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
        kept = [line for line in content.splitlines() if not _is_nav_link_line(line)]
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
