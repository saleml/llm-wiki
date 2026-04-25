"""llm-wiki browser UI.

A local FastAPI + Jinja2 + HTMX app that lets the user:

- ingest a folder (any kind), review LLM-suggested frontmatter per file,
  approve/edit, write canonical pages
- walk a raw Notion export with the same loop plus Notion-specific
  preprocessing (CSV merge, asset rewrite, nav-link stripping)
- browse and manage tags, merge/rename them, extract taxonomy
- review duplicates, dangling links, structural review actions
- reorganize pages between folders
- monitor health (validation findings, stale pages, low-coverage pages,
  interactive link-graph)

The UI is local-only, no auth. Launch with ``llm-wiki ui`` while
``LLM_WIKI_ROOT`` is set.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.templating import Jinja2Templates


UI_DIR = Path(__file__).parent
TEMPLATE_DIR = UI_DIR / "templates"


def create_app(vault: Path, client_factory=None) -> FastAPI:
    """Build a FastAPI app bound to ``vault``.

    ``client_factory`` is a callable that returns an Anthropic-compatible
    client (used by LLM-driven routes). Tests inject a stub; at runtime
    we fall back to ``llm_wiki.llm.build_anthropic_client``.
    """

    from .jobs import JobRegistry
    from .routes.browse import router as browse_router
    from .routes.health import router as health_router
    from .routes.home import router as home_router
    from .routes.ingest import router as ingest_router
    from .routes.notion import router as notion_router
    from .routes.organize import router as organize_router
    from .routes.review import router as review_router
    from .routes.tags import router as tags_router

    templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

    app = FastAPI(
        title="llm-wiki",
        docs_url=None,
        redoc_url=None,
    )
    app.state.vault = Path(vault).resolve()
    app.state.templates = templates
    app.state.client_factory = client_factory
    app.state.jobs = JobRegistry()

    app.include_router(browse_router)
    app.include_router(home_router)
    app.include_router(ingest_router)
    app.include_router(notion_router)
    app.include_router(organize_router)
    app.include_router(review_router)
    app.include_router(tags_router)
    app.include_router(health_router)
    app.state.last_tag_result = None
    app.state.last_review_result = None
    app.state.last_organize_result = None
    app.state.last_health_action = None
    return app


__all__ = ["create_app", "TEMPLATE_DIR", "UI_DIR"]
