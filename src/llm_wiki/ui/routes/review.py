from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ...ingest import find_stale_pages
from ...links import create_stub_page, fix_dangling
from ...review import apply_duplicate_fixes, find_duplicate_groups, run_review
from ...validation import validate_vault


router = APIRouter()


@router.get("/review")
def review_home(request: Request):
    templates = request.app.state.templates
    vault: Path = request.app.state.vault
    validation = validate_vault(vault)
    dups = find_duplicate_groups(vault, threshold=0.9)
    dangling = fix_dangling(vault)
    stale = find_stale_pages(vault)
    return templates.TemplateResponse(
        request,
        "review/index.html",
        {
            "validation": validation,
            "dups": dups,
            "dangling": dangling,
            "stale": stale,
        },
    )


@router.post("/review/structural")
def review_structural(request: Request, mode: str = Form("dry-run")):
    vault = request.app.state.vault
    try:
        if mode == "apply":
            result = run_review(vault, apply_changes=True)
        else:
            result = run_review(vault, apply_changes=False, dry_run=True)
    except RuntimeError as exc:
        templates = request.app.state.templates
        return templates.TemplateResponse(
            request,
            "errors/review_blocked.html",
            {"reason": str(exc), "vault": str(vault)},
            status_code=503,
        )
    request.app.state.last_review_result = {
        "op": "structural",
        "mode": mode,
        "actions": len(
            result.get("applied_actions") or result.get("would_apply_actions") or []
        ),
    }
    return RedirectResponse(url="/review", status_code=303)


@router.post("/review/git-init")
def review_git_init(request: Request):
    """One-click `git init` + initial commit on the vault."""

    import subprocess

    vault = str(request.app.state.vault)
    try:
        subprocess.run(["git", "init", "-q"], cwd=vault, check=True)
        subprocess.run(["git", "add", "-A"], cwd=vault, check=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", "initial vault snapshot"], cwd=vault, check=True
        )
        request.app.state.last_review_result = {"op": "git-init", "ok": True}
    except subprocess.CalledProcessError as exc:
        request.app.state.last_review_result = {
            "op": "git-init",
            "ok": False,
            "error": str(exc),
        }
    return RedirectResponse(url="/review", status_code=303)


@router.post("/review/dedupe")
def review_dedupe(request: Request, threshold: str = Form("0.9")):
    vault = request.app.state.vault
    try:
        t = max(0.0, min(1.0, float(threshold)))
    except ValueError:
        t = 0.9
    result = apply_duplicate_fixes(vault, threshold=t)
    request.app.state.last_review_result = {
        "op": "dedupe",
        "threshold": t,
        "deleted": len(result.get("deleted", [])),
        "aliased": len(result.get("aliased", [])),
    }
    return RedirectResponse(url="/review", status_code=303)


@router.post("/review/dangling/fix")
def review_dangling_fix(
    request: Request, stub_dir: str = Form("stubs")
):
    vault = request.app.state.vault
    result = fix_dangling(vault, create_stubs=True, stub_dir=stub_dir)
    request.app.state.last_review_result = {
        "op": "create-stubs",
        "stubs_created": result["stubs_created_count"],
    }
    return RedirectResponse(url="/review", status_code=303)


@router.post("/review/dangling/stub-one")
def review_dangling_stub_one(
    request: Request,
    target: str = Form(...),
    stub_dir: str = Form("stubs"),
):
    vault = request.app.state.vault
    result = create_stub_page(vault, target.strip(), stub_dir=stub_dir)
    request.app.state.last_review_result = {
        "op": "create-single-stub",
        "target": target,
        "created": result.get("created"),
    }
    return RedirectResponse(url="/review", status_code=303)
