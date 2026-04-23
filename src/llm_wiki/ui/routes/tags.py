from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ...tags import extract_taxonomy, merge_tags, rename_tag, tag_distribution


router = APIRouter()


@router.get("/tags")
def tags_index(request: Request):
    templates = request.app.state.templates
    vault: Path = request.app.state.vault
    dist = tag_distribution(vault)
    return templates.TemplateResponse(
        request, "tags/index.html", {"dist": dist}
    )


@router.post("/tags/rename")
def tags_rename(request: Request, old: str = Form(...), new: str = Form(...)):
    vault = request.app.state.vault
    result = rename_tag(vault, old.strip(), new.strip())
    request.app.state.last_tag_result = result
    return RedirectResponse(url="/tags", status_code=303)


@router.post("/tags/merge")
def tags_merge(
    request: Request,
    sources: str = Form(...),
    destination: str = Form(...),
):
    vault = request.app.state.vault
    source_list = [s.strip() for s in sources.split(",") if s.strip()]
    result = merge_tags(vault, source_list, destination.strip())
    request.app.state.last_tag_result = result
    return RedirectResponse(url="/tags", status_code=303)


@router.post("/tags/extract-taxonomy")
def tags_extract(request: Request, min_count: str = Form("1")):
    vault = request.app.state.vault
    try:
        min_count_i = max(1, int(min_count))
    except ValueError:
        min_count_i = 1
    result = extract_taxonomy(vault, min_count=min_count_i)
    request.app.state.last_tag_result = result
    return RedirectResponse(url="/tags", status_code=303)
