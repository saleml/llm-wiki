from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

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
        },
    )


@router.get("/health/graph.json")
def health_graph(request: Request) -> JSONResponse:
    vault: Path = request.app.state.vault
    from ...indexing import export_graph

    raw = export_graph(vault, "json")
    # export_graph already returns a JSON string; re-parse for the endpoint.
    return JSONResponse(content=json.loads(raw))