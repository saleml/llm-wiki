from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .frontmatter import ensure_required_metadata, load_page
from .links import extract_wikilinks
from .markdown import has_section
from .vault import RESERVED_DIRS, RESERVED_FILES, all_markdown_files, canonical_markdown_files


def validate_vault(vault: Path) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []

    for name in sorted(RESERVED_FILES):
        if not (vault / name).exists():
            findings.append({"severity": "error", "type": "missing_reserved_file", "path": name})
    for name in sorted(RESERVED_DIRS):
        if not (vault / name).exists():
            findings.append({"severity": "error", "type": "missing_reserved_dir", "path": name})

    id_counter: Counter[str] = Counter()
    title_counter: Counter[str] = Counter()
    page_records: list[tuple[Path, str, str]] = []
    known_refs: set[str] = set()
    for path in canonical_markdown_files(vault):
        page = load_page(path)
        page_id = str(page.metadata.get("id", "")).strip()
        title = str(page.metadata.get("title", "")).strip()
        if page_id:
            id_counter.update([page_id])
            known_refs.add(page_id.lower())
        aliases = page.metadata.get("aliases") or []
        if isinstance(aliases, list):
            for alias in aliases:
                known_refs.add(str(alias).lower())
        if title:
            title_counter.update([title.lower()])
        page_records.append((path, page_id, title))

        missing_meta = ensure_required_metadata(page.metadata)
        for field in missing_meta:
            findings.append(
                {
                    "severity": "error",
                    "type": "missing_metadata",
                    "path": str(path.relative_to(vault)),
                    "field": field,
                }
            )

        tags = page.metadata.get("tags")
        if tags is not None and not isinstance(tags, list):
            findings.append(
                {
                    "severity": "error",
                    "type": "invalid_tags",
                    "path": str(path.relative_to(vault)),
                }
            )
        elif isinstance(tags, list):
            bad_tags = [tag for tag in tags if ":" not in str(tag)]
            if bad_tags:
                findings.append(
                    {
                        "severity": "warning",
                        "type": "untyped_tags",
                        "path": str(path.relative_to(vault)),
                        "tags": bad_tags,
                    }
                )

        if not has_section(page.body, "Summary"):
            findings.append(
                {
                    "severity": "error",
                    "type": "missing_section",
                    "path": str(path.relative_to(vault)),
                    "section": "Summary",
                }
            )
        if not has_section(page.body, "Related"):
            findings.append(
                {
                    "severity": "warning",
                    "type": "missing_section",
                    "path": str(path.relative_to(vault)),
                    "section": "Related",
                }
            )

    for path, page_id, title in page_records:
        if page_id and id_counter[page_id] > 1:
            findings.append(
                {
                    "severity": "error",
                    "type": "duplicate_id",
                    "path": str(path.relative_to(vault)),
                    "id": page_id,
                }
            )
        if title and title_counter[title.lower()] > 1:
            findings.append(
                {
                    "severity": "warning",
                    "type": "duplicate_title",
                    "path": str(path.relative_to(vault)),
                    "title": title,
                }
            )

    for path in all_markdown_files(vault):
        page = load_page(path)
        for link in extract_wikilinks(page.body):
            if link.target.lower() not in known_refs:
                findings.append(
                    {
                        "severity": "error",
                        "type": "unresolved_link",
                        "path": str(path.relative_to(vault)),
                        "target": link.target,
                        "line": link.line,
                    }
                )

    errors = [finding for finding in findings if finding["severity"] == "error"]
    warnings = [finding for finding in findings if finding["severity"] == "warning"]
    return {"ok": not errors, "error_count": len(errors), "warning_count": len(warnings), "findings": findings}
