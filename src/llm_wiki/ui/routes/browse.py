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
