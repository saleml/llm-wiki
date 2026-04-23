"""Vault-reorganization primitives: folder tree, bulk moves, tag-driven moves."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .frontmatter import load_page
from .vault import RESERVED_DIRS, RESERVED_FILES, canonical_markdown_files


def folder_summary(vault: Path) -> dict[str, Any]:
    """Count canonical pages per folder for the organize view."""

    counts: dict[str, int] = defaultdict(int)
    pages: list[dict[str, Any]] = []
    for path in canonical_markdown_files(vault):
        rel = path.relative_to(vault)
        folder = str(rel.parent) if len(rel.parts) > 1 else "."
        counts[folder] += 1
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        pages.append(
            {
                "path": str(rel),
                "folder": folder,
                "id": str(page.metadata.get("id") or ""),
                "title": str(page.metadata.get("title") or ""),
                "tags": [str(tag) for tag in (page.metadata.get("tags") or [])],
            }
        )
    return {
        "folders": sorted(counts.items()),
        "pages": sorted(pages, key=lambda p: p["path"]),
    }


def _safe_move(vault: Path, src_rel: str, dst_folder: str) -> dict[str, Any]:
    src = (vault / src_rel).resolve()
    if not src.is_file():
        return {"src": src_rel, "ok": False, "reason": "missing"}
    try:
        src.relative_to(vault)
    except ValueError:
        return {"src": src_rel, "ok": False, "reason": "outside vault"}

    folder = dst_folder.strip().strip("/") or "."
    # Refuse moves into reserved directories.
    first_segment = folder.split("/", 1)[0]
    if first_segment in RESERVED_DIRS or folder in (".", ""):
        target_dir = vault if folder in (".", "") else vault / folder
    else:
        target_dir = vault / folder
    if first_segment in RESERVED_DIRS and folder != "":
        return {"src": src_rel, "ok": False, "reason": f"reserved folder: {first_segment}"}

    target_dir.mkdir(parents=True, exist_ok=True)
    dst = target_dir / src.name
    if dst.resolve() == src:
        return {"src": src_rel, "ok": True, "dst": str(dst.relative_to(vault)), "noop": True}
    if dst.exists():
        return {"src": src_rel, "ok": False, "reason": f"target exists: {dst.relative_to(vault)}"}
    src.rename(dst)
    return {"src": src_rel, "ok": True, "dst": str(dst.relative_to(vault))}


def move_pages(vault: Path, srcs: list[str], dst_folder: str) -> dict[str, Any]:
    """Move a list of canonical pages to ``dst_folder`` (vault-relative)."""

    results = [_safe_move(vault, src, dst_folder) for src in srcs]
    moved = sum(1 for r in results if r["ok"] and not r.get("noop"))
    return {"moved": moved, "total": len(results), "results": results}


def move_by_tag(vault: Path, tag: str, dst_folder: str) -> dict[str, Any]:
    """Move every canonical page carrying ``tag`` into ``dst_folder``."""

    srcs: list[str] = []
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        tags = [str(t) for t in (page.metadata.get("tags") or [])]
        if tag in tags:
            srcs.append(str(path.relative_to(vault)))
    return move_pages(vault, srcs, dst_folder)


def create_folder(vault: Path, folder: str) -> dict[str, Any]:
    """Create a new folder under the vault (refusing reserved names)."""

    clean = folder.strip().strip("/")
    if not clean or clean in (".",):
        return {"ok": False, "reason": "empty folder name"}
    first = clean.split("/", 1)[0]
    if first in RESERVED_DIRS:
        return {"ok": False, "reason": f"reserved: {first}"}
    if clean in RESERVED_FILES:
        return {"ok": False, "reason": "reserved filename"}
    target = vault / clean
    target.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "folder": clean}
