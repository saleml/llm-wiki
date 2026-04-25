from __future__ import annotations

import hashlib
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1
SCHEMA_DIR = ".llm-wiki"
SCHEMA_FILE = "schema.yaml"

INDEX_TEMPLATE = """# Knowledge Index

## Overview
This index is maintained by the llm-wiki skill. Update it after major ingest, review, or restructuring passes.

## Categories
- Add semantic category notes here.

## Tags
- Add or refresh the global typed tag registry here.

## Hubs
- Add important concept hubs and entry pages here.
"""

LOG_TEMPLATE = """# Knowledge Log

Use this file as append-only provenance for ingest, review, restructuring, and thread-derived updates.
"""

RESERVED_FILES = {"index.md", "log.md"}
# Tool-managed: `_sources/` holds raw ingest copies, `_notes/` holds
# agent-authored running notes, `assets/` holds inline media (images,
# PDFs, office docs, etc.) referenced by canonical pages. None of them
# are scanned by the validator as canonical pages.
RESERVED_DIRS = {"_sources", "_notes", "assets"}


def resolve_vault_path(vault_option: Path | None) -> Path:
    if vault_option:
        return vault_option.expanduser().resolve()
    env_vault = os.environ.get("LLM_WIKI_ROOT")
    if env_vault:
        return Path(env_vault).expanduser().resolve()
    return Path.cwd().resolve()


def ensure_vault_exists(vault: Path) -> None:
    if not vault.exists():
        raise FileNotFoundError(f"Vault does not exist: {vault}")
    if not vault.is_dir():
        raise NotADirectoryError(f"Vault path is not a directory: {vault}")


def init_vault(vault: Path) -> dict[str, Any]:
    vault.mkdir(parents=True, exist_ok=True)
    created: list[str] = []

    for directory in sorted(RESERVED_DIRS):
        path = vault / directory
        if not path.exists():
            path.mkdir(parents=True)
            created.append(str(path.relative_to(vault)))

    reserved_content = {
        "index.md": INDEX_TEMPLATE,
        "log.md": LOG_TEMPLATE,
    }
    for name, content in reserved_content.items():
        path = vault / name
        if not path.exists():
            path.write_text(content, encoding="utf-8")
            created.append(name)

    schema_path = write_schema(vault)
    relative_schema = str(schema_path.relative_to(vault))
    if relative_schema not in created:
        created.append(relative_schema)

    return {
        "vault": str(vault),
        "created": created,
        "schema_version": SCHEMA_VERSION,
    }


def _schema_path(vault: Path) -> Path:
    return vault / SCHEMA_DIR / SCHEMA_FILE


def write_schema(vault: Path) -> Path:
    """Write `.llm-wiki/schema.yaml` if it does not already exist."""

    path = _schema_path(vault)
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": SCHEMA_VERSION,
        "created_at": timestamp_now(),
        "created_by": "llm-wiki",
    }
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


def read_schema(vault: Path) -> dict[str, Any] | None:
    """Return the parsed schema file, or None when it is missing or invalid."""

    path = _schema_path(vault)
    if not path.exists():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict):
        return None
    return data


def vault_info(vault: Path) -> dict[str, Any]:
    schema = read_schema(vault)
    recorded = int(schema.get("version", 0)) if schema else None
    return {
        "vault": str(vault),
        "schema_version": recorded,
        "current_schema_version": SCHEMA_VERSION,
        "initialized": schema is not None,
        "schema_path": str(_schema_path(vault).relative_to(vault)),
        "schema": schema,
    }


def resolve_page_arg(vault: Path, page_arg: str) -> Path:
    path = Path(page_arg).expanduser()
    if path.is_absolute():
        return path
    return (vault / path).resolve()


def all_markdown_files(vault: Path) -> list[Path]:
    return sorted(path for path in vault.rglob("*.md") if path.is_file())


def canonical_markdown_files(vault: Path) -> list[Path]:
    pages: list[Path] = []
    for path in all_markdown_files(vault):
        relative = path.relative_to(vault)
        if relative.parts[0] in RESERVED_DIRS:
            continue
        if relative.name in RESERVED_FILES:
            continue
        pages.append(path)
    return pages


def note_markdown_files(vault: Path) -> list[Path]:
    notes_dir = vault / "_notes"
    if not notes_dir.exists():
        return []
    return sorted(path for path in notes_dir.rglob("*.md") if path.is_file())


def unique_source_path(vault: Path, source: Path) -> Path:
    digest = hashlib.sha1(source.read_bytes()).hexdigest()[:10]
    safe_stem = "".join(ch.lower() if ch.isalnum() else "-" for ch in source.stem).strip("-") or "source"
    filename = f"{safe_stem}-{digest}{source.suffix.lower()}"
    return vault / "_sources" / filename


def timestamp_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def append_log(vault: Path, event_type: str, subject: str, lines: list[str] | None = None) -> None:
    path = vault / "log.md"
    entry_lines = [f"## [{timestamp_now()}] {event_type} | {subject}"]
    if lines:
        entry_lines.extend(lines)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n\n" + "\n".join(entry_lines) + "\n")
