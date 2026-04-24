"""Raw Notion export migration (two-pass).

Pass 1 ("plan"): walks the export, classifies each page, attaches sibling
database CSVs, and asks the LLM for a Suggestion. Builds a
``source → canonical_id`` map so wikilinks can be resolved before any
file is written.

Pass 2 ("write", only when ``apply_changes`` is True): re-reads each
planned page, rewrites internal ``.md`` / ``.csv`` references as
``[[wikilink]]``s (using the id map built in pass 1), inlines remaining
relative paths into ``<vault>/assets/``, and writes the canonical page.

Both passes are resumable: plan results are persisted in
``<vault>/.llm-wiki/notion_state.json`` so a crashed run can restart
without re-spending LLM tokens.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .frontmatter import render_markdown
from .llm import Suggestion, TaxonomyHint, load_taxonomy, suggest_page
from .importing import (
    attach_database_csv,
    classify_page,
    collect_unreferenced_assets,
    inline_assets_into_vault,
    reconstruct_notion_path,
    slugify,
    strip_notion_ids,
    unique_path,
)
from .vault import append_log
import os


STATE_FILE = "notion_state.json"
REPORT_FILE = "notion_report.csv"
STATE_DIR = ".llm-wiki"
STATE_VERSION = 2  # bump when the state-file shape changes incompatibly


def _state_path(vault: Path) -> Path:
    return vault / STATE_DIR / STATE_FILE


def load_state(vault: Path) -> dict[str, Any]:
    path = _state_path(vault)
    if not path.exists():
        return {"version": STATE_VERSION, "plan": {}, "records": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"version": STATE_VERSION, "plan": {}, "records": {}}
    if data.get("version") != STATE_VERSION:
        return {"version": STATE_VERSION, "plan": {}, "records": {}}
    data.setdefault("plan", {})
    data.setdefault("records", {})
    # Errored plan entries are retried on the next run — otherwise a transient
    # failure (bad API key, network blip) would freeze that page forever.
    data["plan"] = {
        k: v
        for k, v in data["plan"].items()
        if v.get("skipped_reason") != "error"
    }
    data["records"] = {
        k: v for k, v in data["records"].items() if not v.get("error")
    }
    return data


def save_state(vault: Path, state: dict[str, Any]) -> None:
    path = _state_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    state["version"] = STATE_VERSION
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _iter_markdown(source_root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(source_root):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith(".md"):
                files.append(Path(dirpath) / name)
    return files


def _write_csv_report(vault: Path, records: dict[str, dict[str, Any]]) -> Path:
    import csv as _csv

    path = vault / STATE_DIR / REPORT_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "source",
        "notion_path",
        "classification",
        "nav_ratio",
        "skipped_reason",
        "target_id",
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
        for source_key, rec in records.items():
            sug = rec.get("suggestion") or {}
            w.writerow(
                {
                    "source": source_key,
                    "notion_path": rec.get("notion_path", ""),
                    "classification": rec.get("classification", ""),
                    "nav_ratio": f"{rec.get('nav_ratio', 0):.2f}",
                    "skipped_reason": rec.get("skipped_reason") or "",
                    "target_id": rec.get("target_id") or "",
                    "output_path": rec.get("output_path") or "",
                    "csv_attached": rec.get("csv_attached") or "",
                    "assets_copied": ",".join(rec.get("assets_copied") or []),
                    "error": rec.get("error") or "",
                    "suggested_filename": sug.get("filename", ""),
                    "suggested_title": sug.get("title", ""),
                    "suggested_description": sug.get("description", ""),
                    "suggested_tags": ",".join(sug.get("tags", []) or []),
                }
            )
    return path


_LEADING_H1_RE = __import__("re").compile(r"^\s*# (?!#)[^\n]*\n+")


def _strip_leading_h1(body: str) -> str:
    """Drop every consecutive leading `# title` line (and trailing blanks).

    Notion sometimes exports a page whose body starts with the title H1
    written *twice*. Stripping just one would still leave a duplicate
    next to the title we prepend ourselves.
    """

    out = body.lstrip("\n")
    while True:
        new = _LEADING_H1_RE.sub("", out, count=1)
        if new == out:
            return out
        out = new.lstrip("\n")


def _compose_page_body(suggestion: Suggestion, body: str) -> str:
    title = suggestion.title or "Untitled"
    parts = [f"# {title}", ""]
    if suggestion.summary:
        parts.extend(["## Summary", suggestion.summary.strip(), ""])
    # Strip any leading '# Page Title' from the source body; otherwise we
    # double-print the title (the LLM-suggested one above plus the
    # original H1 from the Notion export).
    parts.extend([_strip_leading_h1(body).strip(), ""])
    parts.extend(["## Related", ""])
    return "\n".join(parts).rstrip() + "\n"


_HUB_LINK_RE = __import__("re").compile(
    r"\[([^\]]*)\]\((?!https?://|//|mailto:|#)([^)]+)\)"
)


def _compose_hub_body(
    title: str,
    source_file: Path,
    source_root: Path,
    id_map: dict[Path, str],
    csv_id_map: dict[Path, str],
) -> tuple[str, int]:
    """Build a hub page's body as `## Related` wikilinks to its children.

    Returns (body_text, resolved_link_count).
    """

    from urllib.parse import unquote

    raw = source_file.read_text(encoding="utf-8", errors="ignore")
    items: list[str] = []
    seen: set[str] = set()
    resolved = 0
    for match in _HUB_LINK_RE.finditer(raw):
        label = (match.group(1) or "").strip()
        url = unquote(match.group(2)).split("#", 1)[0]
        if not url.endswith((".md", ".csv")):
            continue
        target = (source_file.parent / url).resolve()
        try:
            target.relative_to(source_root.resolve())
        except ValueError:
            continue
        target_id = id_map.get(target) or csv_id_map.get(target)
        if not target_id or target_id in seen:
            continue
        seen.add(target_id)
        resolved += 1
        label_text = label or target_id
        if label_text == target_id:
            items.append(f"- [[{target_id}]]")
        else:
            items.append(f"- [[{target_id}|{label_text}]]")

    parts = [f"# {title}", "", "## Summary", f"Hub page. See pages below.", "", "## Related"]
    parts.extend(items)
    parts.append("")
    return "\n".join(parts).rstrip() + "\n", resolved


def _page_metadata(
    *,
    notion_path: str,
    suggestion: Suggestion,
    source_rel: str,
    csv_rel: str | None,
    target_id: str,
    parent_id: str | None = None,
) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "id": target_id,
        "title": suggestion.title or target_id.replace("-", " ").title(),
        "tags": list(suggestion.tags),
        "updated_at": datetime.now().strftime("%Y-%m-%d"),
    }
    if parent_id:
        parent_tag = f"parent/{parent_id}"
        if parent_tag not in meta["tags"]:
            meta["tags"].append(parent_tag)
        # Obsidian renders frontmatter `[[wikilink]]` strings as clickable
        # Link-typed properties even without per-user property-type config.
        meta["parent"] = f"[[{parent_id}]]"
    if suggestion.description:
        meta["description"] = suggestion.description
    meta["notion_path"] = notion_path
    origins = [source_rel]
    if csv_rel:
        origins.append(csv_rel)
    meta["source_origin"] = origins
    return meta


def _build_parent_map(
    source_root: Path, all_files: list[Path]
) -> dict[Path, Path]:
    """For each markdown source, find the sibling .md whose stem matches
    its enclosing folder's name (Notion's "parent" relationship).
    Returns ``{child.resolve(): parent.resolve()}`` for every child that
    has a sibling parent file.
    """

    parents: dict[Path, Path] = {}
    for f in all_files:
        folder = f.parent
        folder_clean = strip_notion_ids(folder.name)
        if not folder_clean:
            continue
        try:
            siblings = list(folder.parent.glob("*.md"))
        except OSError:
            continue
        for sibling in siblings:
            if sibling.resolve() == f.resolve():
                continue
            if strip_notion_ids(sibling.stem) == folder_clean:
                parents[f.resolve()] = sibling.resolve()
                break
    return parents


def rewrite_pages_from_plan(vault: Path) -> dict[str, Any]:
    """Clear written outputs from notion_state.json and delete the canonical
    pages they wrote, so a follow-up `migrate_notion_raw(..., apply_changes=True)`
    re-runs pass 2 with whatever the latest body-composition logic is.

    Returns ``{"deleted": <n>, "cleared_records": <n>}``.
    """

    state = load_state(vault)
    deleted = 0
    cleared = 0
    for source_key, rec in state.get("records", {}).items():
        out = rec.get("output_path")
        if out:
            target = vault / out
            if target.exists():
                target.unlink()
                deleted += 1
            rec.pop("output_path", None)
            rec.pop("assets_copied", None)
            rec.pop("hub_links_resolved", None)
            cleared += 1
    save_state(vault, state)
    # Wipe the assets/ folder so namespaced asset copies don't accumulate.
    assets_dir = vault / "assets"
    if assets_dir.exists():
        import shutil as _shutil

        _shutil.rmtree(assets_dir)
    return {"deleted_canonical_pages": deleted, "cleared_records": cleared}


def migrate_notion_raw(
    vault: Path,
    source_root: Path,
    *,
    apply_changes: bool = False,
    limit: int | None = None,
    client: Any | None = None,
    taxonomy: TaxonomyHint | None = None,
    model: str | None = None,
    on_record: Callable[[dict[str, Any]], None] | None = None,
    resume: bool = True,
    exclude_patterns: list[str] | None = None,
    rewrite: bool = False,
) -> dict[str, Any]:
    """Migrate a raw Notion export into ``vault`` in two passes.

    When ``apply_changes`` is False, pass 1 still runs (LLM is called so a
    dry-run preview is meaningful). Pass 2 writes canonical pages only
    when ``apply_changes`` is True.
    """

    source_root = source_root.resolve()
    vault = vault.resolve()
    if not source_root.is_dir():
        raise NotADirectoryError(f"Source root does not exist: {source_root}")

    assets_dir = vault / "assets"
    taxonomy = taxonomy or load_taxonomy(vault)

    if rewrite and apply_changes:
        rewrite_pages_from_plan(vault)

    state = load_state(vault) if resume else {"version": STATE_VERSION, "plan": {}, "records": {}}
    plan: dict[str, dict[str, Any]] = state.get("plan", {})
    records: dict[str, dict[str, Any]] = state.get("records", {})

    # ── Pass 1: plan ──────────────────────────────────────────────────────
    all_files = _iter_markdown(source_root)
    if exclude_patterns:
        import fnmatch

        def _excluded(p: Path) -> bool:
            rel = str(p.relative_to(source_root))
            return any(fnmatch.fnmatch(rel, pat) for pat in exclude_patterns)

        all_files = [p for p in all_files if not _excluded(p)]

    # Defer building the Anthropic client until pass 1 actually needs one.
    # On a fully-planned resume this means pass 2 can run with no API key.
    needs_client = any(
        str(p.relative_to(source_root)) not in plan for p in all_files
    )
    if client is None and needs_client:
        from .llm import build_anthropic_client

        client = build_anthropic_client()

    new_plans = 0
    for source in all_files:
        source_key = str(source.relative_to(source_root))
        if source_key in plan:
            continue
        if limit is not None and new_plans >= limit:
            break

        notion_path = reconstruct_notion_path(source, source_root)
        raw_body = source.read_text(encoding="utf-8", errors="ignore")
        classification = classify_page(raw_body)

        base_record = {
            "notion_path": notion_path,
            "classification": classification.kind,
            "nav_ratio": classification.nav_ratio,
        }

        if classification.kind == "pure-index":
            if classification.nav_link_count > 0:
                # Preserve as a hub page. No LLM call; the body will be
                # re-generated during pass 2 as `## Related` wikilinks.
                raw_title = strip_notion_ids(source.stem)
                target_id = slugify(raw_title)
                hub_suggestion = Suggestion(
                    filename=target_id,
                    title=raw_title,
                    description=f"Hub page for {raw_title}.",
                    summary="",
                    tags=["type/hub"],
                )
                plan[source_key] = {
                    "skipped": False,
                    "is_hub": True,
                    **base_record,
                    "target_id": target_id,
                    "suggestion": asdict(hub_suggestion),
                    "csv_attached": None,
                }
                records[source_key] = {
                    **base_record,
                    "is_hub": True,
                    "target_id": target_id,
                    "suggestion": asdict(hub_suggestion),
                }
                new_plans += 1
                if on_record is not None:
                    on_record({"phase": "plan", "source": source_key, **plan[source_key]})
                continue
            # truly empty — skip
            plan[source_key] = {"skipped": True, **base_record, "skipped_reason": "pure-index"}
            records[source_key] = {**base_record, "skipped_reason": "pure-index"}
            new_plans += 1
            if on_record is not None:
                on_record({"phase": "plan", "source": source_key, **plan[source_key]})
            continue

        effective = classification.content
        merged_body, csv_attached = attach_database_csv(effective, source)
        csv_rel = (
            str(csv_attached.relative_to(source_root)) if csv_attached is not None else None
        )

        try:
            suggestion = suggest_page(
                client,
                preview=merged_body,
                source_path_hint=notion_path,
                taxonomy=taxonomy,
                **({"model": model} if model else {}),
            )
        except Exception as exc:  # noqa: BLE001
            plan[source_key] = {
                "skipped": True,
                **base_record,
                "skipped_reason": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
            records[source_key] = {**base_record, "error": f"{type(exc).__name__}: {exc}"}
            new_plans += 1
            if on_record is not None:
                on_record({"phase": "plan", "source": source_key, **plan[source_key]})
            continue

        target_id = slugify(suggestion.filename)
        plan[source_key] = {
            "skipped": False,
            **base_record,
            "target_id": target_id,
            "csv_attached": csv_rel,
            "suggestion": asdict(suggestion),
        }
        records[source_key] = {
            **base_record,
            "target_id": target_id,
            "csv_attached": csv_rel,
            "suggestion": asdict(suggestion),
        }
        new_plans += 1
        if on_record is not None:
            on_record({"phase": "plan", "source": source_key, **plan[source_key]})

    # Persist the plan so LLM work is never redone unnecessarily.
    save_state(vault, {"plan": plan, "records": records})

    # ── Build id maps from the plan ────────────────────────────────────────
    id_map: dict[Path, str] = {}
    csv_id_map: dict[Path, str] = {}
    for source_key, entry in plan.items():
        if entry.get("skipped"):
            continue
        abs_source = (source_root / source_key).resolve()
        id_map[abs_source] = entry["target_id"]
        if entry.get("csv_attached"):
            abs_csv = (source_root / entry["csv_attached"]).resolve()
            csv_id_map[abs_csv] = entry["target_id"]

    # ── Pass 2: write (only on --apply) ────────────────────────────────────
    standalone_assets: list[dict[str, str]] = []
    if apply_changes:
        parent_map = _build_parent_map(source_root, all_files)
        for source_key, entry in plan.items():
            if entry.get("skipped") or entry.get("user_skipped"):
                continue
            existing = records.get(source_key, {})
            if existing.get("output_path"):
                continue  # already written in a previous run

            source = source_root / source_key
            suggestion = Suggestion(**entry["suggestion"])
            target_id = entry["target_id"]

            if entry.get("is_hub"):
                body_text, resolved_count = _compose_hub_body(
                    title=suggestion.title,
                    source_file=source,
                    source_root=source_root,
                    id_map=id_map,
                    csv_id_map=csv_id_map,
                )
                copied: list[Path] = []
                metadata = _page_metadata(
                    notion_path=entry["notion_path"],
                    suggestion=suggestion,
                    source_rel=source_key,
                    csv_rel=None,
                    target_id=target_id,
                )
                # hub-specific tag so the agent can distinguish later
                if "type/hub" not in metadata["tags"]:
                    metadata["tags"] = list(metadata["tags"]) + ["type/hub"]
                target_path = unique_path(vault / f"{target_id}.md")
                actual_id = target_path.stem
                if actual_id != target_id:
                    # Filename collided; keep the in-frontmatter id consistent
                    # with the file on disk and alias the original so any
                    # already-written wikilink still resolves.
                    metadata["id"] = actual_id
                    aliases = list(metadata.get("aliases") or [])
                    if target_id not in aliases:
                        aliases.append(target_id)
                    metadata["aliases"] = aliases
                    id_map[(source_root / source_key).resolve()] = actual_id
                target_path.write_text(
                    render_markdown(metadata, body_text), encoding="utf-8"
                )
                records[source_key] = {
                    **records.get(source_key, {}),
                    "output_path": str(target_path.relative_to(vault)),
                    "assets_copied": [],
                    "hub_links_resolved": resolved_count,
                }
                if on_record is not None:
                    on_record({"phase": "write", "source": source_key, **records[source_key]})
                save_state(vault, {"plan": plan, "records": records})
                continue

            raw_body = source.read_text(encoding="utf-8", errors="ignore")
            # Pass 2 writes the page from the *full* body, not the
            # nav-stripped classifier output. Stripping was only useful as
            # an LLM-context optimization in pass 1; for the written page
            # we want to keep every parent→child markdown link so the link
            # rewriter can turn it into a [[wikilink]] (and Obsidian's
            # backlinks pane lights up for the child).
            merged_body, _ = attach_database_csv(raw_body, source)

            rewritten, copied = inline_assets_into_vault(
                merged_body,
                source_dir=source.parent,
                assets_dir=assets_dir,
                file_stem=target_id,
                id_map=id_map,
                csv_id_map=csv_id_map,
                source_root=source_root,
            )

            parent_source = parent_map.get(source.resolve())
            parent_id = (
                id_map.get(parent_source) if parent_source is not None else None
            )
            metadata = _page_metadata(
                notion_path=entry["notion_path"],
                suggestion=suggestion,
                source_rel=source_key,
                csv_rel=entry.get("csv_attached"),
                target_id=target_id,
                parent_id=parent_id,
            )
            body_text = _compose_page_body(suggestion, rewritten)
            target_path = unique_path(vault / f"{target_id}.md")
            actual_id = target_path.stem
            if actual_id != target_id:
                metadata["id"] = actual_id
                aliases = list(metadata.get("aliases") or [])
                if target_id not in aliases:
                    aliases.append(target_id)
                metadata["aliases"] = aliases
                id_map[(source_root / source_key).resolve()] = actual_id
            target_path.write_text(render_markdown(metadata, body_text), encoding="utf-8")

            records[source_key] = {
                **records.get(source_key, {}),
                "output_path": str(target_path.relative_to(vault)),
                "assets_copied": [str(p.relative_to(vault)) for p in copied],
            }
            if on_record is not None:
                on_record({"phase": "write", "source": source_key, **records[source_key]})

            save_state(vault, {"plan": plan, "records": records})

        standalone_assets = collect_unreferenced_assets(source_root, assets_dir)
        append_log(
            vault,
            "migrate-raw",
            f"notion source={source_root}",
            lines=[
                f"- processed: {sum(1 for r in records.values() if r.get('output_path'))}",
                f"- skipped_pure_index: {sum(1 for r in records.values() if r.get('skipped_reason') == 'pure-index')}",
                f"- errors: {sum(1 for r in records.values() if r.get('error'))}",
            ],
        )
        _write_csv_report(vault, records)

    # ── Summarize ──────────────────────────────────────────────────────────
    processed = sum(1 for r in records.values() if r.get("output_path"))
    planned = sum(
        1
        for e in plan.values()
        if not e.get("skipped") and e.get("target_id")
    )
    errored = sum(1 for r in records.values() if r.get("error"))
    skipped_idx = sum(1 for r in records.values() if r.get("skipped_reason") == "pure-index")

    return {
        "source_root": str(source_root),
        "vault": str(vault),
        "dry_run": not apply_changes,
        "planned_count": planned,
        "processed_count": processed,
        "skipped_pure_index_count": skipped_idx,
        "error_count": errored,
        "total_count": len(records),
        "records": records,
        "id_map_size": len(id_map),
        "csv_id_map_size": len(csv_id_map),
        "standalone_assets": standalone_assets,
        "report_path": str((vault / STATE_DIR / REPORT_FILE).relative_to(vault))
        if apply_changes
        else None,
    }
