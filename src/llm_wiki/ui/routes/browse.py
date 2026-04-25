"""Server-side filesystem browser for the path-input controls.

Returns an HTMX-ready HTML fragment. Clicking a directory updates the
fragment in place; the bottom of the fragment exposes the currently-
visited absolute path so the caller can copy it into the form input.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request


router = APIRouter()


@router.get("/api/browse")
def browse(request: Request, path: str = ""):
    templates = request.app.state.templates
    raw = path.strip()
    if not raw:
        raw = str(Path.home())
    target = Path(raw).expanduser().resolve()
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"path does not exist: {target}")
    if not target.is_dir():
        target = target.parent

    try:
        entries = sorted(
            (
                entry
                for entry in target.iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            ),
            key=lambda e: e.name.lower(),
        )
    except PermissionError:
        entries = []

    # Show breadcrumb up to root for click-to-jump navigation.
    breadcrumbs: list[tuple[str, Path]] = []
    cursor = target
    while True:
        breadcrumbs.append((cursor.name or "/", cursor))
        if cursor == cursor.parent:
            break
        cursor = cursor.parent
    breadcrumbs.reverse()

    return templates.TemplateResponse(
        request,
        "_browse.html",
        {
            "current": str(target),
            "parent": str(target.parent) if target.parent != target else None,
            "entries": [{"name": e.name, "path": str(e)} for e in entries],
            "breadcrumbs": breadcrumbs,
            "home": str(Path.home()),
        },
    )


@router.get("/api/page-preview")
def page_preview(request: Request, path: str):
    """Hover-preview popover for a vault-relative path (or alias)."""

    from ...frontmatter import load_page

    vault: Path = request.app.state.vault
    raw = path.strip()
    target = (vault / raw).resolve()
    try:
        target.relative_to(vault.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="path escapes vault")
    if not target.is_file():
        return request.app.state.templates.TemplateResponse(
            request,
            "_page_preview.html",
            {"path": raw, "missing": True, "page": None, "body_preview": ""},
        )
    try:
        page = load_page(target)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"could not read page: {exc}")
    body_preview = " ".join(page.body.split())[:600]
    return request.app.state.templates.TemplateResponse(
        request,
        "_page_preview.html",
        {
            "path": raw,
            "missing": False,
            "page": page,
            "body_preview": body_preview,
        },
    )
