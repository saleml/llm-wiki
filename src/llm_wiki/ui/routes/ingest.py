from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse


router = APIRouter()


def _registry(request: Request):
    reg = getattr(request.app.state, "jobs", None)
    if reg is None:
        from ..jobs import JobRegistry

        reg = JobRegistry()
        request.app.state.jobs = reg
    return reg


def _client(request: Request):
    factory = request.app.state.client_factory
    if factory is None:
        from ...llm import build_anthropic_client

        return build_anthropic_client()
    return factory()


def _llm_or_error_page(request: Request):
    """Return (client, None) or (None, error_response) for LLM-required routes."""

    factory = request.app.state.client_factory
    if factory is not None:
        return factory(), None
    from ...llm import has_anthropic_credentials

    ok, reason = has_anthropic_credentials()
    if not ok:
        templates = request.app.state.templates
        response = templates.TemplateResponse(
            request,
            "errors/needs_llm.html",
            {"reason": reason},
            status_code=503,
        )
        return None, response
    from ...llm import build_anthropic_client

    return build_anthropic_client(), None


@router.get("/ingest")
def ingest_form(request: Request):
    templates = request.app.state.templates
    jobs = _registry(request).all()
    jobs.sort(key=lambda j: -j.started_at)
    return templates.TemplateResponse(
        request,
        "ingest/form.html",
        {"jobs": jobs},
    )


@router.post("/ingest")
def ingest_start(
    request: Request,
    source: str = Form(...),
    exclude: str = Form(""),
    notion_mode: str = Form(""),
):
    vault = request.app.state.vault
    reg = _registry(request)
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_dir():
        raise HTTPException(status_code=400, detail=f"Not a directory: {source_path}")

    client, err_response = _llm_or_error_page(request)
    if err_response is not None:
        return err_response

    job = reg.create(source_root=str(source_path), vault=str(vault))
    excludes = [pat.strip() for pat in exclude.splitlines() if pat.strip()]

    def _target(job):
        from ...migrate_raw import migrate_notion_raw

        total_holder = {"value": None}

        def _on_record(rec: dict):
            job.records.append(rec)
            job.progress = len(job.records)
            if total_holder["value"] is None:
                # first record: estimate total based on filesystem walk
                from ...migrate_raw import _iter_markdown

                total_holder["value"] = len(_iter_markdown(source_path))
                job.total = total_holder["value"]

        result = migrate_notion_raw(
            vault=Path(vault),
            source_root=source_path,
            apply_changes=False,  # plan-only
            client=client,
            on_record=_on_record,
            exclude_patterns=excludes,
        )
        job.result = result
        job.phase = "ready"
        job.finished_at = time.time()

    reg.run_in_background(job, _target)
    return RedirectResponse(url=f"/ingest/{job.id}", status_code=303)


@router.get("/ingest/{job_id}")
def ingest_status(request: Request, job_id: str):
    templates = request.app.state.templates
    job = _registry(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    # Render full page or the polling fragment depending on HTMX header.
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "ingest/_progress.html", {"job": job}
        )
    template = "ingest/review.html" if job.phase == "ready" else "ingest/progress.html"
    if job.phase == "done":
        template = "ingest/done.html"
    elif job.phase == "error":
        template = "ingest/error.html"
    return templates.TemplateResponse(request, template, {"job": job})


@router.post("/ingest/{job_id}/apply")
async def ingest_apply(request: Request, job_id: str):
    job = _registry(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    if job.phase != "ready":
        raise HTTPException(status_code=409, detail=f"Job is in phase {job.phase}")

    form = await request.form()
    # Each row has inputs named source[<key>][<field>]
    selected: set[str] = set()
    overrides: dict[str, dict[str, object]] = {}
    for key, value in form.multi_items():
        if not key.startswith("source[") or not key.endswith("]"):
            continue
        # key shape: source[<source_path>][<field>]
        inner = key[len("source[") : -1]
        if "][" not in inner:
            continue
        source_key, field = inner.split("][", 1)
        if field == "selected":
            if value == "on":
                selected.add(source_key)
        else:
            overrides.setdefault(source_key, {})[field] = value

    # Persist the edited state into the on-disk plan so the background
    # writer re-reads overridden suggestions.
    from ...migrate_raw import load_state, save_state

    state = load_state(Path(job.vault))
    for source_key, fields in overrides.items():
        plan_entry = state["plan"].get(source_key)
        if not plan_entry or plan_entry.get("skipped"):
            continue
        sug = plan_entry.get("suggestion") or {}
        if "title" in fields:
            sug["title"] = str(fields["title"]).strip()
        if "description" in fields:
            sug["description"] = str(fields["description"]).strip()
        if "summary" in fields:
            sug["summary"] = str(fields["summary"]).strip()
        if "tags" in fields:
            sug["tags"] = [
                tag.strip() for tag in str(fields["tags"]).split(",") if tag.strip()
            ]
        if "filename" in fields:
            sug["filename"] = str(fields["filename"]).strip() or sug.get("filename", "")
            plan_entry["target_id"] = sug["filename"]
        plan_entry["suggestion"] = sug
        state["plan"][source_key] = plan_entry
    # Anything NOT in `selected` gets marked skipped for this pass.
    for source_key, entry in state["plan"].items():
        if entry.get("skipped"):
            continue
        if source_key not in selected:
            entry["user_skipped"] = True
            state["plan"][source_key] = entry
        else:
            entry.pop("user_skipped", None)
    save_state(Path(job.vault), state)

    client, err_response = _llm_or_error_page(request)
    if err_response is not None:
        return err_response

    job.phase = "writing"
    job.progress = 0
    job.records.clear()

    def _target(job):
        from ...migrate_raw import migrate_notion_raw

        def _on_record(rec: dict):
            if rec.get("phase") == "write":
                job.records.append(rec)
                job.progress = len(job.records)

        result = migrate_notion_raw(
            vault=Path(job.vault),
            source_root=Path(job.source_root),
            apply_changes=True,
            client=client,
            on_record=_on_record,
        )
        job.result = result
        job.phase = "done"
        job.finished_at = time.time()

    _registry(request).run_in_background(job, _target)
    return RedirectResponse(url=f"/ingest/{job_id}", status_code=303)
