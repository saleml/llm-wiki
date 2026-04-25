"""Back-compatible re-exports.

This module used to hold the entire import pipeline; the code now lives
in ``llm_wiki.importing``. The names below are kept here so older
imports (``from llm_wiki.notion import classify_page`` etc.) keep
working. Prefer importing from ``llm_wiki.importing`` in new code.
"""

from __future__ import annotations

from .importing import (  # noqa: F401
    IdStripper,
    NOTION,
    PageClassification,
    attach_database_csv,
    classify_page,
    collect_unreferenced_assets,
    csv_to_markdown_table,
    find_matching_csv,
    inline_assets_into_vault,
    reconstruct_breadcrumb,
    reconstruct_notion_path,
    slugify,
    strip_notion_ids,
    unique_path,
)

__all__ = [
    "IdStripper",
    "NOTION",
    "PageClassification",
    "attach_database_csv",
    "classify_page",
    "collect_unreferenced_assets",
    "csv_to_markdown_table",
    "find_matching_csv",
    "inline_assets_into_vault",
    "reconstruct_breadcrumb",
    "reconstruct_notion_path",
    "slugify",
    "strip_notion_ids",
    "unique_path",
]
