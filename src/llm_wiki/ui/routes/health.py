from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ...frontmatter import load_page
from ...indexing import inspect_vault
from ...ingest import find_stale_pages
from ...review import build_recommendations
from ...validation import validate_vault
from ...vault import canonical_markdown_files


router = APIRouter()


def _coverage_bucket(metadata: dict) -> str:
    return str(metadata.get("coverage") or "unknown").lower()


def _collect_low_coverage(vault: Path) -> list[dict]:
    results: list[dict] = []
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        if _coverage_bucket(page.metadata) == "low":
            results.append(
                {
                    "path": str(path.relative_to(vault)),
                    "id": str(page.metadata.get("id") or ""),
                    "title": str(page.metadata.get("title") or ""),
                    "updated_at": str(page.metadata.get("updated_at") or ""),
                }
            )
    return results


@router.get("/health")
def health_home(request: Request):
    templates = request.app.state.templates
    vault: Path = request.app.state.vault
    validation = validate_vault(vault)
    stale = find_stale_pages(vault)
    low_cov = _collect_low_coverage(vault)
    inspection = inspect_vault(vault)
    recommendations = build_recommendations(vault)

    finding_types = Counter((f["severity"], f["type"]) for f in validation["findings"])
    finding_summary = sorted(
        (
            {"severity": sev, "type": t, "count": n}
            for (sev, t), n in finding_types.items()
        ),
        key=lambda x: (x["severity"], -x["count"]),
    )

    return templates.TemplateResponse(
        request,
        "health/index.html",
        {
            "validation": validation,
            "finding_summary": finding_summary,
            "stale": stale,
            "low_coverage": low_cov,
            "inspection": inspection,
            "recommendations": recommendations,
            "quick_fixes": FINDING_QUICK_FIXES,
        },
    )


@router.get("/health/graph.json")
def health_graph(request: Request) -> JSONResponse:
    vault: Path = request.app.state.vault
    from ...indexing import export_graph

    raw = export_graph(vault, "json")
    # export_graph already returns a JSON string; re-parse for the endpoint.
    return JSONResponse(content=json.loads(raw))


# Mapping from finding-type to a route + label that fixes / addresses it.
FINDING_QUICK_FIXES: dict[str, tuple[str, str]] = {
    "duplicate_id": ("/review", "Open Review → Dedupe"),
    "duplicate_title": ("/review", "Open Review → Dedupe"),
    "missing_section": ("/review", "Run Structural Review"),
    "unresolved_link": ("/review", "Open Review → Dangling links"),
    "untyped_tags": ("/tags", "Open Tags"),
    "invalid_coverage": ("/tags", "Inspect tags"),
    "low_coverage_stale": ("/health", "Mark sources stale →"),
    "missing_metadata": ("/ingest", "Open Ingest"),
}


@router.post("/health/fix-all-dangling")
def health_fix_all_dangling(request: Request):
    """One-click create stubs for every unresolved wikilink target."""

    from ...links import fix_dangling

    vault = request.app.state.vault
    result = fix_dangling(vault, create_stubs=True, stub_dir="stubs")
    request.app.state.last_health_action = {
        "op": "fix-all-dangling",
        "stubs_created": result["stubs_created_count"],
    }
    return RedirectResponse(url="/health", status_code=303)


@router.post("/health/mark-stale-as-low")
def health_mark_stale(request: Request):
    """Set `coverage: low` on every page that `ingest stale` flags."""

    from ...frontmatter import load_page

    vault = request.app.state.vault
    stale = find_stale_pages(vault)
    touched = 0
    for entry in stale.get("stale", []):
        target = vault / entry["page"]
        if not target.exists():
            continue
        try:
            page = load_page(target)
        except Exception:  # noqa: BLE001
            continue
        if str(page.metadata.get("coverage") or "").lower() != "low":
            page.metadata["coverage"] = "low"
            page.write()
            touched += 1
    request.app.state.last_health_action = {
        "op": "mark-stale-as-low",
        "marked": touched,
    }
    return RedirectResponse(url="/health", status_code=303)


@router.post("/health/suggest-fixes")
def health_suggest_fixes(request: Request):
    """Build a list of LLM-and-deterministic fixes for every finding."""

    from .ingest import _llm_or_error_page, _registry
    from ...ai_suggest import suggest_health_fixes, serialize_fixes

    vault = request.app.state.vault
    client, err = _llm_or_error_page(request)
    if err is not None:
        return err
    reg = _registry(request)
    job = reg.create(source_root=str(vault), vault=str(vault))
    job.phase = "suggesting-fixes"

    def _target(job):
        try:
            fixes = suggest_health_fixes(client, vault)
            job.result = {"fixes": serialize_fixes(fixes), "count": len(fixes)}
            job.phase = "ready"
        except Exception as exc:  # noqa: BLE001
            job.phase = "error"
            job.error = f"{type(exc).__name__}: {exc}"
        finally:
            import time

            job.finished_at = time.time()

    reg.run_in_background(job, _target)
    return RedirectResponse(url=f"/health/fixes-job/{job.id}", status_code=303)


@router.get("/health/fixes-job/{job_id}")
def health_fixes_job(request: Request, job_id: str):
    from .ingest import _registry

    job = _registry(request).get(job_id)
    if job is None:
        return RedirectResponse(url="/health", status_code=303)
    templates = request.app.state.templates
    template = "health/fixes_progress.html"
    if job.phase == "ready":
        template = "health/fixes_review.html"
    elif job.phase == "error":
        template = "errors/needs_llm.html"
    return templates.TemplateResponse(request, template, {"job": job})


@router.post("/health/apply-fixes/{job_id}")
async def health_apply_fixes(request: Request, job_id: str):
    """Apply every checked fix in the bulk-review form."""

    from .ingest import _registry
    from ...ai_suggest import HealthFix, apply_health_fix

    vault = request.app.state.vault
    job = _registry(request).get(job_id)
    if job is None or not (job.result and job.result.get("fixes")):
        return RedirectResponse(url="/health", status_code=303)

    form = await request.form()
    indexes = {int(v) for k, v in form.multi_items() if k == "fix"}
    applied = 0
    failed = 0
    for idx, fix_dict in enumerate(job.result["fixes"]):
        if idx not in indexes:
            continue
        try:
            fix = HealthFix(**fix_dict)
            res = apply_health_fix(vault, fix)
            if res.get("ok"):
                applied += 1
            else:
                failed += 1
        except Exception:  # noqa: BLE001
            failed += 1
    request.app.state.last_health_action = {
        "op": "bulk-fix",
        "applied": applied,
        "failed": failed,
        "total_proposed": len(job.result["fixes"]),
    }
    return RedirectResponse(url="/health", status_code=303)


@router.post("/health/rate-coverage")
def health_rate_coverage(request: Request):
    """Walk every canonical page, ask Claude (in batches) for `low|med|high`."""

    from .ingest import _llm_or_error_page, _registry
    from ...ai_suggest import rate_coverage_for_vault

    vault = request.app.state.vault
    client, err = _llm_or_error_page(request)
    if err is not None:
        return err
    reg = _registry(request)
    job = reg.create(source_root=str(vault), vault=str(vault))
    job.phase = "rating-coverage"

    def _target(job):
        def _on_progress(p):
            job.progress = p.get("completed", 0) or 0
            job.total = p.get("total", 0) or 0

        result = rate_coverage_for_vault(
            client,
            vault,
            on_progress=_on_progress,
        )
        job.result = result
        import time

        job.phase = "done"
        job.finished_at = time.time()

    reg.run_in_background(job, _target)
    request.app.state.last_health_action = {
        "op": "rate-coverage-started",
        "job_id": job.id,
    }
    return RedirectResponse(url=f"/health/coverage-job/{job.id}", status_code=303)


@router.get("/health/coverage-job/{job_id}")
def health_coverage_job(request: Request, job_id: str):
    """Polling page for the coverage-rating background job."""

    from .ingest import _registry

    job = _registry(request).get(job_id)
    if job is None:
        return RedirectResponse(url="/health", status_code=303)
    templates = request.app.state.templates
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "health/_coverage_progress.html", {"job": job}
        )
    return templates.TemplateResponse(
        request, "health/coverage_job.html", {"job": job}
    )


@router.post("/health/run-structural")
def health_run_structural(request: Request):
    """Run structural-review apply (with friendly git-init guard)."""

    from ...review import run_review

    vault = request.app.state.vault
    try:
        result = run_review(vault, apply_changes=True)
        request.app.state.last_health_action = {
            "op": "structural-review",
            "actions": len(result.get("applied_actions") or []),
        }
    except RuntimeError as exc:
        templates = request.app.state.templates
        return templates.TemplateResponse(
            request,
            "errors/review_blocked.html",
            {"reason": str(exc), "vault": str(vault)},
            status_code=503,
        )
    return RedirectResponse(url="/health", status_code=303)