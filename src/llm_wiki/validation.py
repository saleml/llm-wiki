from __future__ import annotations

import os
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .frontmatter import ensure_required_metadata, load_page
from .links import extract_wikilinks, resolve_page
from .markdown import has_section
from .vault import RESERVED_DIRS, RESERVED_FILES, all_markdown_files, canonical_markdown_files


VALID_COVERAGE_VALUES = {"low", "med", "high", "unknown"}


def _stale_days_threshold(default: int = 30) -> int:
    value = os.environ.get("LLM_WIKI_STALE_DAYS")
    if not value:
        return default
    try:
        return max(0, int(value))
    except ValueError:
        return default


def _parse_updated_at(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        text = value.strip().rstrip("Z")
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    return None


def _check_coverage(
    metadata: dict[str, Any],
    findings: list[dict[str, Any]],
    relative: str,
    stale_days: int,
) -> None:
    if "coverage" not in metadata:
        return
    raw = metadata["coverage"]
    value = str(raw).strip().lower()
    if value not in VALID_COVERAGE_VALUES:
        findings.append(
            {
                "severity": "warning",
                "type": "invalid_coverage",
                "path": relative,
                "value": str(raw),
            }
        )
        return
    if value != "low":
        return
    updated_dt = _parse_updated_at(metadata.get("updated_at"))
    if updated_dt is None:
        return
    age = datetime.now() - updated_dt
    if age > timedelta(days=stale_days):
        findings.append(
            {
                "severity": "warning",
                "type": "low_coverage_stale",
                "path": relative,
                "days_old": age.days,
                "stale_days_threshold": stale_days,
            }
        )


def validate_vault(vault: Path, stale_days: int | None = None) -> dict[str, Any]:
    if stale_days is None:
        stale_days = _stale_days_threshold()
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
    for path in canonical_markdown_files(vault):
        page = load_page(path)
        page_id = str(page.metadata.get("id", "")).strip()
        title = str(page.metadata.get("title", "")).strip()
        if page_id:
            id_counter.update([page_id])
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
            bad_tags = [tag for tag in tags if ":" not in str(tag) and "/" not in str(tag)]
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

        _check_coverage(
            page.metadata, findings, str(path.relative_to(vault)), stale_days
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
            try:
                resolve_page(vault, link.target)
            except LookupError:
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
