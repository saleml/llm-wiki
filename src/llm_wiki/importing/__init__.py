"""Import primitives for migrating arbitrary markdown corpora into a vault.

Public API:
- ``ids.strip_notion_ids`` and the ``IdStripper`` registry for tool-specific
  filename suffixes.
- ``paths.reconstruct_breadcrumb`` / ``slugify`` / ``unique_path`` for path
  normalization.
- ``classify.classify_page`` for nav-vs-content detection (works on any
  markdown, not just Notion).
- ``assets.inline_assets_into_vault`` / ``collect_unreferenced_assets`` for
  asset rewriting.
- ``databases.attach_database_csv`` for Notion-style ``.md`` + ``.csv``
  database pairing.

Add new export tools as a sibling module (e.g. ``logseq.py`` for Logseq's
journal/page conventions) plus an entry in ``ids.py``.
"""

from __future__ import annotations

from .assets import (
    collect_unreferenced_assets,
    inline_assets_into_vault,
)
from .classify import PageClassification, classify_page
from .databases import (
    attach_database_csv,
    csv_to_markdown_table,
    find_matching_csv,
)
from .ids import IdStripper, NOTION, strip_notion_ids
from .paths import (
    reconstruct_breadcrumb,
    reconstruct_notion_path,
    slugify,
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
