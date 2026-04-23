"""Raw Notion export migration.

Walks an unzipped "Notion Markdown & CSV" export, classifies each page,
merges sibling database CSVs, rewrites inline assets into the vault's
``assets/`` folder, calls the LLM for a structured suggestion, and writes
the resulting canonical page. Resumable: progress is persisted to
``<vault>/.llm-wiki/notion_state.json``.

Designed for both CLI-driven one-shot migrations and UI-driven per-page
review (the UI reads the same dry-run report and lets the user edit
suggestions before writing).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .frontmatter import render_markdown
from .llm import (
    Suggestion,
    TaxonomyHint,
    load_taxonomy,
    suggest_page,
)
from .notion import (
    PageClassification,
    attach_database_csv,
    classify_page,
    collect_unreferenced_assets,
    inline_assets_into_vault,
    reconstruct_notion_path,
    slugify,
    unique_path,
)
from .vault import append_log


STATE_FILE = "notion_state.json"
REPORT_FILE = "notion_report.csv"
STATE_DIR = ".llm-wiki"


@dataclass
class MigrationRecord:
    source: str
    notion_path: str
    classification: str
    nav_ratio: float
    skipped_reason: str | None
    suggestion: dict[str, Any] | None
    output_path: str | None
    csv_attached: str | None
    assets_copied: list[str]
    error: str | None = None


def _state_path(vault: Path) -> Path:
    return vault / STATE_DIR / STATE_FILE


def load_state(vault: Path) -> dict[str, Any]:
    path = _state_path(vault)
    if not path.exists():
        return {"done": [], "records": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"done": [], "records": []}


def save_state(vault: Path, state: dict[str, Any]) -> None:
    path = _state_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _write_csv_report(vault: Path, records: list[MigrationRecord]) -> Path:
    import csv as _csv

    path = vault / STATE_DIR / REPORT_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "source",
        "notion_path",
        "classification",
        "nav_ratio",
        "skipped_reason",
        "output_path",
        "csv_attached",
        "assets_copied",
        "error",
        "suggested_filename",
        "suggested_title",
        "suggested_description",
        "suggested_tags",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for rec in records:
            sug = rec.suggestion or {}
            w.writerow(
                {
                    "source": rec.source,
                    "notion_path": rec.notion_path,
                    "classification": rec.classification,
                    "nav_ratio": f"{rec.nav_ratio:.2f}",
                    "skipped_reason": rec.skipped_reason or "",
                    "output_path": rec.output_path or "",
                    "csv_attached": rec.csv_attached or "",
                    "assets_copied": ",".join(rec.assets_copied),
                    "error": rec.error or "",
                    "suggested_filename": sug.get("filename", ""),
                    "suggested_title": sug.get("title", ""),
                    "suggested_description": sug.get("description", ""),
                    "suggested_tags": ",".join(sug.get("tags", []) or []),
                }
            )
    return path


def _iter_markdown(source_root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(source_root):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith(".md"):
                files.append(Path(dirpath) / name)
    return files


def _page_metadata(
    *,
    notion_path: str,
    suggestion: Suggestion,
    source: Path,
    csv_attached: Path | None,
    source_root: Path,
) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "id": slugify(suggestion.filename),
        "title": suggestion.title or slugify(suggestion.filename).replace("-", " ").title(),
        "tags": suggestion.tags,
        "updated_at": datetime.now().strftime("%Y-%m-%d"),
    }
    if suggestion.description:
        meta["description"] = suggestion.description
    meta["notion_path"] = notion_path
    origins: list[str] = [str(source.relative_to(source_root))]
    if csv_attached is not None:
        origins.append(str(csv_attached.relative_to(source_root)))
    meta["source_origin"] = origins
    return meta


def _compose_page(
    suggestion: Suggestion,
    body: str,
) -> str:
    title = suggestion.title or "Untitled"
    segments = [f"# {title}", ""]
    if suggestion.summary:
        segments.extend(["## Summary", suggestion.summary.strip(), ""])
    segments.extend([body.strip(), ""])
    segments.extend(["## Related", ""])
    return "\n".join(segments).rstrip() + "\n"


def migrate_notion_raw(
    vault: Path,
    source_root: Path,
    *,
    apply_changes: bool = False,
    limit: int | None = None,
    client: Any | None = None,
    taxonomy: TaxonomyHint | None = None,
    model: str | None = None,
    on_record: Callable[[MigrationRecord], None] | None = None,
    resume: bool = True,
) -> dict[str, Any]:
    """Migrate a raw Notion export into the vault.

    ``client`` must implement ``.messages.create``; when ``None``, an
    Anthropic client is constructed from ``ANTHROPIC_API_KEY``.

    When ``apply_changes`` is False, suggestions are still computed (the
    LLM is still called) but nothing is written to the vault — this is the
    preview mode used by the UI before the user approves edits.
    """

    source_root = source_root.resolve()
    vault = vault.resolve()
    if not source_root.is_dir():
        raise NotADirectoryError(f"Source root does not exist: {source_root}")

    assets_dir = vault / "assets"
    taxonomy = taxonomy or load_taxonomy(vault)

    if client is None:
        from .llm import build_anthropic_client

        client = build_anthropic_client()

    state = load_state(vault) if resume else {"done": [], "records": []}
    done: set[str] = set(state.get("done", []))
    records: list[MigrationRecord] = [
        MigrationRecord(**rec) for rec in state.get("records", [])
    ]

    all_files = _iter_markdown(source_root)
    remaining = [p for p in all_files if str(p) not in done]
    if limit is not None:
        remaining = remaining[:limit]

    for source in remaining:
        notion_path = reconstruct_notion_path(source, source_root)
        raw_body = source.read_text(encoding="utf-8", errors="ignore")
        classification = classify_page(raw_body)

        if classification.kind == "pure-index":
            record = MigrationRecord(
                source=str(source.relative_to(source_root)),
                notion_path=notion_path,
                classification=classification.kind,
                nav_ratio=classification.nav_ratio,
                skipped_reason="pure-index",
                suggestion=None,
                output_path=None,
                csv_attached=None,
                assets_copied=[],
            )
            records.append(record)
            done.add(str(source))
            if on_record is not None:
                on_record(record)
            if apply_changes:
                state["done"] = sorted(done)
                state["records"] = [asdict(r) for r in records]
                save_state(vault, state)
            continue

        effective_body = classification.content
        merged_body, csv_attached = attach_database_csv(effective_body, source)

        try:
            suggestion = suggest_page(
                client,
                preview=merged_body,
                source_path_hint=notion_path,
                taxonomy=taxonomy,
                **({"model": model} if model else {}),
            )
        except Exception as exc:  # noqa: BLE001
            record = MigrationRecord(
                source=str(source.relative_to(source_root)),
                notion_path=notion_path,
                classification=classification.kind,
                nav_ratio=classification.nav_ratio,
                skipped_reason=None,
                suggestion=None,
                output_path=None,
                csv_attached=str(csv_attached.relative_to(source_root))
                if csv_attached is not None
                else None,
                assets_copied=[],
                error=f"{type(exc).__name__}: {exc}",
            )
            records.append(record)
            if on_record is not None:
                on_record(record)
            continue

        output_path: Path | None = None
        assets_copied: list[Path] = []

        if apply_changes:
            rewritten, copied = inline_assets_into_vault(
                merged_body,
                source_dir=source.parent,
                assets_dir=assets_dir,
                file_stem=slugify(suggestion.filename),
            )
            assets_copied = copied
            metadata = _page_metadata(
                notion_path=notion_path,
                suggestion=suggestion,
                source=source,
                csv_attached=csv_attached,
                source_root=source_root,
            )
            body_text = _compose_page(suggestion, rewritten)
            target = unique_path(vault / f"{slugify(suggestion.filename)}.md")
            target.write_text(render_markdown(metadata, body_text), encoding="utf-8")
            output_path = target

            done.add(str(source))

        record = MigrationRecord(
            source=str(source.relative_to(source_root)),
            notion_path=notion_path,
            classification=classification.kind,
            nav_ratio=classification.nav_ratio,
            skipped_reason=None,
            suggestion=asdict(suggestion),
            output_path=str(output_path.relative_to(vault)) if output_path else None,
            csv_attached=str(csv_attached.relative_to(source_root))
            if csv_attached is not None
            else None,
            assets_copied=[str(p.relative_to(vault)) for p in assets_copied],
        )
        records.append(record)
        if on_record is not None:
            on_record(record)

        if apply_changes:
            state["done"] = sorted(done)
            state["records"] = [asdict(r) for r in records]
            save_state(vault, state)

    standalone_assets: list[dict[str, str]] = []
    if apply_changes:
        standalone_assets = collect_unreferenced_assets(source_root, assets_dir)
        append_log(
            vault,
            "migrate-raw",
            f"notion source={source_root}",
            lines=[
                f"- processed: {sum(1 for r in records if r.skipped_reason is None and r.error is None)}",
                f"- skipped_pure_index: {sum(1 for r in records if r.skipped_reason == 'pure-index')}",
                f"- errors: {sum(1 for r in records if r.error)}",
            ],
        )

    report_path: Path | None = None
    if apply_changes:
        report_path = _write_csv_report(vault, records)

    return {
        "source_root": str(source_root),
        "vault": str(vault),
        "dry_run": not apply_changes,
        "processed_count": sum(
            1 for r in records if r.skipped_reason is None and r.error is None
        ),
        "skipped_pure_index_count": sum(
            1 for r in records if r.skipped_reason == "pure-index"
        ),
        "error_count": sum(1 for r in records if r.error),
        "total_count": len(records),
        "records": [asdict(r) for r in records],
        "standalone_assets": standalone_assets,
        "report_path": str(report_path.relative_to(vault))
        if report_path is not None
        else None,
    }
