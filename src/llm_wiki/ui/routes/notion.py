from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse


router = APIRouter()

DEFAULT_EXCLUDES = [
    "MAIN HQ*/**",
    "Untitled*.md",
]


def _looks_like_notion_export(path: Path) -> dict[str, object]:
    """Heuristic check that ``path`` resembles a raw Notion export."""

    facts: dict[str, object] = {
        "exists": path.is_dir(),
        "has_index_html": (path / "index.html").is_file(),
        "has_id_suffixed_files": False,
        "has_csv_pairs": False,
        "md_count": 0,
    }
    if not facts["exists"]:
        return facts
    import re

    hex_re = re.compile(r" [0-9a-f]{32}\.md$")
    md_files = list(path.rglob("*.md"))
    facts["md_count"] = len(md_files)
    facts["has_id_suffixed_files"] = any(hex_re.search(str(p)) for p in md_files[:100])
    csv_files = list(path.rglob("*.csv"))
    facts["has_csv_pairs"] = any("_all.csv" in p.name for p in csv_files[:50])
    return facts


@router.get("/notion")
def notion_landing(request: Request):
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request,
        "notion/landing.html",
        {"default_excludes": DEFAULT_EXCLUDES},
    )


@router.post("/notion/detect")
def notion_detect(request: Request, source: str = Form(...)):
    templates = request.app.state.templates
    path = Path(source).expanduser().resolve()
    facts = _looks_like_notion_export(path)
    return templates.TemplateResponse(
        request, "notion/_detect.html", {"facts": facts, "source": str(path)}
    )


@router.post("/notion/start")
def notion_start(request: Request, source: str = Form(...)):
    path = Path(source).expanduser().resolve()
    if not path.is_dir():
        raise HTTPException(status_code=400, detail=f"Not a directory: {path}")
    # Re-use the generic /ingest POST path by redirecting through it.
    # Keep the route idempotent and give users Notion-flavored defaults.
    exclude_blob = "\n".join(DEFAULT_EXCLUDES)
    from .ingest import _client, _registry

    vault = request.app.state.vault
    reg = _registry(request)
    job = reg.create(source_root=str(path), vault=str(vault))
    client = _client(request)

    def _target(job):
        from ...migrate_raw import _iter_markdown, migrate_notion_raw

        total_holder = {"value": None}

        def _on_record(rec: dict):
            job.records.append(rec)
            job.progress = len(job.records)
            if total_holder["value"] is None:
                total_holder["value"] = len(_iter_markdown(path))
                job.total = total_holder["value"]

        result = migrate_notion_raw(
            vault=Path(vault),
            source_root=path,
            apply_changes=False,
            client=client,
            on_record=_on_record,
            exclude_patterns=DEFAULT_EXCLUDES,
        )
        job.result = result
        import time

        job.finished_at = time.time()
        job.phase = "ready"

    reg.run_in_background(job, _target)
    return RedirectResponse(url=f"/ingest/{job.id}", status_code=303)
