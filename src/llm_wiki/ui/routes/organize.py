from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ...organize import create_folder, folder_summary, move_by_tag, move_pages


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
