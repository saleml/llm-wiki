from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ...ai_suggest import (
    serialize_merge_groups,
    suggest_tag_merges,
)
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


@router.post("/tags/suggest-merges")
def tags_suggest_merges(
    request: Request,
    prefix: str = Form(...),
    target_count: str = Form(...),
):
    """HTMX-driven endpoint: ask Claude for merge groups under a prefix."""

    from .ingest import _llm_or_error_page

    vault = request.app.state.vault
    templates = request.app.state.templates
    client, err = _llm_or_error_page(request)
    if err is not None:
        return err

    try:
        target = max(1, int(target_count))
    except ValueError:
        target = 50
    dist = tag_distribution(vault)
    entries = dict(dist["by_prefix"]).get(prefix, [])
    suggestion = suggest_tag_merges(
        client,
        prefix=prefix,
        tags_with_counts=entries,
        target_count=target,
    )
    return templates.TemplateResponse(
        request,
        "tags/_merge_suggestions.html",
        {
            "prefix": prefix,
            "target": target,
            "current_count": len(entries),
            "groups": suggestion.groups,
            "raw_response": suggestion.raw_response,
            "parse_error": suggestion.parse_error,
            "model": suggestion.model,
        },
    )


@router.post("/tags/apply-merge")
def tags_apply_merge(
    request: Request,
    prefix: str = Form(...),
    target: str = Form(...),
    sources: str = Form(...),
):
    """Apply one Claude-suggested merge: <sources>/<prefix> → <target>/<prefix>."""

    vault = request.app.state.vault
    src_list = [f"{prefix}/{s.strip()}" for s in sources.split(",") if s.strip()]
    dest_full = f"{prefix}/{target.strip()}"
    result = merge_tags(vault, src_list, dest_full)
    request.app.state.last_tag_result = {"op": "ai-merge", **result}
    return RedirectResponse(url="/tags", status_code=303)


@router.post("/tags/apply-merges")
async def tags_apply_merges(request: Request):
    """Bulk-apply selected merge groups in one form submit.

    Each checked group arrives as a `merge` form field with value
    `<target>|<source-csv>`. Unchecked groups are absent.
    """

    vault = request.app.state.vault
    form = await request.form()
    prefix = str(form.get("prefix", "")).strip()
    if not prefix:
        return RedirectResponse(url="/tags", status_code=303)

    selected = [v for k, v in form.multi_items() if k == "merge"]
    total_replaced = 0
    total_pages = 0
    applied: list[dict[str, str]] = []
    for raw in selected:
        if "|" not in raw:
            continue
        target, sources_csv = raw.split("|", 1)
        target = target.strip()
        srcs = [s.strip() for s in sources_csv.split(",") if s.strip()]
        if not target or not srcs:
            continue
        full_srcs = [f"{prefix}/{s}" for s in srcs]
        full_target = f"{prefix}/{target}"
        res = merge_tags(vault, full_srcs, full_target)
        total_replaced += res.get("replaced", 0)
        total_pages += res.get("touched_pages", 0)
        applied.append({"target": target, "sources": srcs})
    request.app.state.last_tag_result = {
        "op": "ai-merge-bulk",
        "groups_applied": len(applied),
        "tag_instances_replaced": total_replaced,
        "pages_touched": total_pages,
        "applied": applied,
    }
    return RedirectResponse(url="/tags", status_code=303)
