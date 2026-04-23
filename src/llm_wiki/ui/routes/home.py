from __future__ import annotations

from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Request

from ...frontmatter import load_page
from ...validation import validate_vault
from ...vault import canonical_markdown_files, vault_info


router = APIRouter()


def _vault_stats(vault: Path) -> dict:
    pages = canonical_markdown_files(vault)
    tag_counter: Counter[str] = Counter()
    coverage_counter: Counter[str] = Counter()
    for path in pages:
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        tags = page.metadata.get("tags") or []
        if isinstance(tags, list):
            tag_counter.update(str(tag) for tag in tags)
        cov = str(page.metadata.get("coverage") or "unknown").lower()
        coverage_counter[cov] += 1
    return {
        "page_count": len(pages),
        "tag_count": len(tag_counter),
        "top_tags": tag_counter.most_common(10),
        "coverage": dict(coverage_counter),
    }


@router.get("/api/health")
def api_health(request: Request) -> dict:
    vault = request.app.state.vault
    info = vault_info(vault)
    return {"ok": True, "vault": str(vault), "schema_version": info["schema_version"]}


@router.get("/")
def home(request: Request):
    templates = request.app.state.templates
    vault: Path = request.app.state.vault
    info = vault_info(vault)
    stats = _vault_stats(vault)
    validation = validate_vault(vault)
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "vault": str(vault),
            "schema_version": info["schema_version"],
            "initialized": info["initialized"],
            "stats": stats,
            "validation": {
                "errors": validation["error_count"],
                "warnings": validation["warning_count"],
            },
        },
    )
