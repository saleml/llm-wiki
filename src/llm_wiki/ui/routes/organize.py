from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ...ai_suggest import suggest_organization
from ...organize import create_folder, folder_summary, move_by_tag, move_pages
from ...tags import tag_distribution


router = APIRouter()


@router.get("/organize")
def organize_home(request: Request):
    templates = request.app.state.templates
    vault: Path = request.app.state.vault
    summary = folder_summary(vault)
    return templates.TemplateResponse(
        request, "organize/index.html", {"summary": summary}
    )


@router.post("/organize/create-folder")
def organize_create_folder(request: Request, folder: str = Form(...)):
    vault = request.app.state.vault
    result = create_folder(vault, folder)
    request.app.state.last_organize_result = {"op": "create-folder", **result}
    return RedirectResponse(url="/organize", status_code=303)


@router.post("/organize/move")
async def organize_move(request: Request):
    vault = request.app.state.vault
    form = await request.form()
    srcs = [v for k, v in form.multi_items() if k == "src"]
    dst = str(form.get("dst_folder", "")).strip()
    result = move_pages(vault, srcs, dst)
    request.app.state.last_organize_result = {"op": "move", **result}
    return RedirectResponse(url="/organize", status_code=303)


@router.post("/organize/move-by-tag")
def organize_move_by_tag(
    request: Request, tag: str = Form(...), dst_folder: str = Form(...)
):
    vault = request.app.state.vault
    result = move_by_tag(vault, tag.strip(), dst_folder.strip())
    request.app.state.last_organize_result = {"op": "move-by-tag", **result}
    return RedirectResponse(url="/organize", status_code=303)


@router.post("/organize/suggest")
def organize_suggest(
    request: Request, target_folders: str = Form("12")
):
    """Ask Claude for a folder reorganization plan."""

    from .ingest import _llm_or_error_page

    vault = request.app.state.vault
    templates = request.app.state.templates
    client, err = _llm_or_error_page(request)
    if err is not None:
        return err
    try:
        target = max(1, int(target_folders))
    except ValueError:
        target = 12
    summary = folder_summary(vault)
    dist = tag_distribution(vault)
    actions = suggest_organization(
        client,
        folder_summary=summary,
        tag_distribution=dist,
        target_folders=target,
    )
    return templates.TemplateResponse(
        request,
        "organize/_suggestions.html",
        {"actions": actions, "target": target},
    )


@router.post("/organize/apply-action")
def organize_apply_action(
    request: Request,
    kind: str = Form(...),
    folder: str = Form(""),
    tag: str = Form(""),
):
    vault = request.app.state.vault
    if kind == "create-folder":
        result = create_folder(vault, folder.strip())
    elif kind == "move-tagged":
        result = move_by_tag(vault, tag.strip(), folder.strip())
    else:
        result = {"ok": False, "reason": f"unknown kind: {kind}"}
    request.app.state.last_organize_result = {"op": f"ai-{kind}", **result}
    return RedirectResponse(url="/organize", status_code=303)


@router.post("/organize/apply-actions")
async def organize_apply_actions(request: Request):
    """Bulk-apply selected suggested actions in one form submit."""

    vault = request.app.state.vault
    form = await request.form()
    selected = [v for k, v in form.multi_items() if k == "action"]
    counts = {"created_folders": 0, "tag_moves": 0, "moved_pages": 0, "skipped": 0}
    for raw in selected:
        # encoding: "<kind>|<folder>|<tag>"
        parts = raw.split("|", 2)
        if len(parts) != 3:
            counts["skipped"] += 1
            continue
        kind, folder, tag = (s.strip() for s in parts)
        if kind == "create-folder" and folder:
            create_folder(vault, folder)
            counts["created_folders"] += 1
        elif kind == "move-tagged" and tag and folder:
            res = move_by_tag(vault, tag, folder)
            counts["tag_moves"] += 1
            counts["moved_pages"] += res.get("moved", 0)
        else:
            counts["skipped"] += 1
    request.app.state.last_organize_result = {
        "op": "ai-bulk-apply",
        **counts,
    }
    return RedirectResponse(url="/organize", status_code=303)
