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


@router.post("/notion/rewrite")
def notion_rewrite(request: Request):
    """Re-flow every page from the saved plan with the latest body logic.

    No LLM tokens are spent. Pre-existing canonical pages are deleted,
    `assets/` is wiped, and pass 2 re-runs against the saved plan.
    """

    from .ingest import _registry
    from ...migrate_raw import _state_path, load_state, migrate_notion_raw

    vault = request.app.state.vault
    state = load_state(vault)
    if not state.get("plan"):
        return RedirectResponse(url="/notion?msg=no-plan", status_code=303)

    # Re-derive the source_root from the first plan entry's relative key.
    # All plan keys are relative to source_root, but we don't store the
    # absolute root anywhere. The state file lives at <vault>/.llm-wiki —
    # we ask the user to re-supply the source via the form.
    raise HTTPException(
        status_code=400,
        detail="Use POST /notion/rewrite-from with `source=<path>` to re-flow.",
    )


@router.post("/notion/rewrite-from")
def notion_rewrite_from(request: Request, source: str = Form(...)):
    from .ingest import _registry
    from ...migrate_raw import migrate_notion_raw

    vault = request.app.state.vault
    path = Path(source).expanduser().resolve()
    if not path.is_dir():
        raise HTTPException(status_code=400, detail=f"Not a directory: {path}")

    reg = _registry(request)
    job = reg.create(source_root=str(path), vault=str(vault))

    def _target(job):
        # No client needed: pass 2 only, plan is reused.
        result = migrate_notion_raw(
            vault=Path(vault),
            source_root=path,
            apply_changes=True,
            client=None,
            rewrite=True,
        )
        job.result = result
        import time

        job.finished_at = time.time()
        job.phase = "done"

    reg.run_in_background(job, _target)
    return RedirectResponse(url=f"/ingest/{job.id}", status_code=303)


@router.post("/notion/start")
def notion_start(request: Request, source: str = Form(...)):
    path = Path(source).expanduser().resolve()
    if not path.is_dir():
        raise HTTPException(status_code=400, detail=f"Not a directory: {path}")
    from .ingest import _llm_or_error_page, _registry

    vault = request.app.state.vault
    client, err_response = _llm_or_error_page(request)
    if err_response is not None:
        return err_response

    reg = _registry(request)
    job = reg.create(source_root=str(path), vault=str(vault))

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
