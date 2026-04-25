from __future__ import annotations

import json
from pathlib import Path

import click

from .context import AppContext
from .frontmatter import add_field_value, load_page, set_field
from .indexing import GRAPH_EXPORT_FORMATS, export_graph, inspect_vault
from .ingest import drain_inbox, find_stale_pages, ingest_paths, watch_inbox
from .links import (
    add_related_link,
    backlinks,
    extract_wikilinks,
    fix_dangling,
    resolve_page,
)
from .migrate import migrate_notion
from .migrate_raw import migrate_notion_raw
from .review import apply_duplicate_fixes, find_duplicate_groups, run_review
from .validation import validate_vault
from .vault import init_vault, resolve_page_arg, vault_info


def emit(data: object) -> None:
    click.echo(json.dumps(data, indent=2, sort_keys=True))


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option(
    "--vault",
    type=click.Path(path_type=Path, file_okay=False),
    envvar="LLM_WIKI_ROOT",
    default=None,
    help="Override the target knowledge vault root.",
)
@click.pass_context
def main(ctx: click.Context, vault: Path | None) -> None:
    """llm-wiki support CLI."""

    ctx.obj = AppContext(vault_option=vault)


@main.group()
def vault() -> None:
    """Vault operations."""


@vault.command("init")
@click.pass_obj
def vault_init(app: AppContext) -> None:
    emit(init_vault(app.vault_path()))


@vault.command("info")
@click.pass_obj
def vault_info_cmd(app: AppContext) -> None:
    emit(vault_info(app.existing_vault()))


@main.group()
def ingest() -> None:
    """Ingest operations."""


@ingest.command("add")
@click.argument("paths", nargs=-1, type=click.Path(path_type=Path, exists=True, dir_okay=False))
@click.pass_obj
def ingest_add(app: AppContext, paths: tuple[Path, ...]) -> None:
    vault = app.existing_vault()
    try:
        emit(ingest_paths(vault, list(paths)))
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@ingest.command("stale")
@click.pass_obj
def ingest_stale(app: AppContext) -> None:
    """Report canonical pages whose tracked sources have changed on disk."""

    emit(find_stale_pages(app.existing_vault()))


@ingest.command("watch")
@click.option(
    "--inbox",
    type=click.Path(path_type=Path, file_okay=False),
    default=None,
    help="Directory to watch (default: <vault>/_sources/inbox).",
)
@click.option(
    "--once/--loop",
    default=False,
    help="Drain existing files and exit (default is to keep watching).",
)
@click.pass_obj
def ingest_watch(app: AppContext, inbox: Path | None, once: bool) -> None:
    """Auto-ingest files dropped into the inbox directory.

    Emits one JSON outcome line per file processed. Processed files move to
    `<inbox>/.processed/`; failed files move to `<inbox>/.failed/`.
    """

    vault = app.existing_vault()

    def _emit_outcome(outcome: dict[str, object]) -> None:
        click.echo(json.dumps(outcome))

    watch_inbox(vault, inbox, once=once, on_outcome=_emit_outcome)


@main.group()
def meta() -> None:
    """Frontmatter operations."""


@meta.command("get")
@click.argument("file", type=str)
@click.argument("field", type=str)
@click.pass_obj
def meta_get(app: AppContext, file: str, field: str) -> None:
    try:
        page = load_page(resolve_page_arg(app.existing_vault(), file))
        emit({"file": str(page.path), "field": field, "value": page.metadata.get(field)})
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc


@meta.command("set")
@click.argument("file", type=str)
@click.argument("field", type=str)
@click.argument("value", type=str)
@click.pass_obj
def meta_set(app: AppContext, file: str, field: str, value: str) -> None:
    try:
        page = load_page(resolve_page_arg(app.existing_vault(), file))
        stored = set_field(page, field, value)
        page.write()
        emit({"file": str(page.path), "field": field, "value": stored})
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@meta.command("add")
@click.argument("file", type=str)
@click.argument("field", type=str)
@click.argument("value", type=str)
@click.pass_obj
def meta_add(app: AppContext, file: str, field: str, value: str) -> None:
    try:
        page = load_page(resolve_page_arg(app.existing_vault(), file))
        stored = add_field_value(page, field, value)
        page.write()
        emit({"file": str(page.path), "field": field, "value": stored})
    except (FileNotFoundError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@main.group()
def page() -> None:
    """Page operations."""


@page.command("resolve")
@click.argument("id_or_alias", type=str)
@click.pass_obj
def page_resolve(app: AppContext, id_or_alias: str) -> None:
    try:
        emit(resolve_page(app.existing_vault(), id_or_alias))
    except LookupError as exc:
        raise click.ClickException(str(exc)) from exc


@main.group()
def links() -> None:
    """Link operations."""


@links.command("extract")
@click.argument("file", type=str)
@click.pass_obj
def links_extract(app: AppContext, file: str) -> None:
    try:
        page = load_page(resolve_page_arg(app.existing_vault(), file))
        emit(
            {
                "file": str(page.path),
                "links": [
                    {
                        "target": link.target,
                        "anchor": link.anchor,
                        "label": link.label,
                        "line": link.line,
                        "raw": link.raw,
                    }
                    for link in extract_wikilinks(page.body)
                ],
            }
        )
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc


@links.command("backlinks")
@click.argument("page_id", type=str)
@click.pass_obj
def links_backlinks(app: AppContext, page_id: str) -> None:
    emit({"page_id": page_id, "backlinks": backlinks(app.existing_vault(), page_id)})


@links.command("fix-dangling")
@click.option(
    "--create-stubs/--no-create-stubs",
    default=False,
    help="Create stub canonical pages for each unresolved target so inbound wikilinks resolve.",
)
@click.option(
    "--stub-dir",
    default="stubs",
    show_default=True,
    help="Directory (relative to vault) where stubs are written when --create-stubs is set. Use '.' for vault root.",
)
@click.pass_obj
def links_fix_dangling_cmd(app: AppContext, create_stubs: bool, stub_dir: str) -> None:
    emit(
        fix_dangling(
            app.existing_vault(), create_stubs=create_stubs, stub_dir=stub_dir
        )
    )


@links.command("add-related")
@click.argument("file", type=str)
@click.argument("target_id", type=str)
@click.option("--label", default=None, help="Optional display label.")
@click.option("--note", default=None, help="Optional note appended to the bullet.")
@click.pass_obj
def links_add_related(app: AppContext, file: str, target_id: str, label: str | None, note: str | None) -> None:
    vault = app.existing_vault()
    try:
        emit(add_related_link(vault, resolve_page_arg(vault, file), target_id, label=label, note=note))
    except (FileNotFoundError, LookupError) as exc:
        raise click.ClickException(str(exc)) from exc


@main.group()
def index() -> None:
    """Index inspection operations."""


@index.command("inspect")
@click.pass_obj
def index_inspect(app: AppContext) -> None:
    emit(inspect_vault(app.existing_vault()))


@index.group("graph")
def index_graph() -> None:
    """Link-graph operations."""


@index_graph.command("export")
@click.option(
    "--format",
    "fmt",
    type=click.Choice(list(GRAPH_EXPORT_FORMATS), case_sensitive=False),
    default="mermaid",
    show_default=True,
)
@click.option(
    "--out",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
    help="Write the output to this file instead of stdout.",
)
@click.pass_obj
def index_graph_export(app: AppContext, fmt: str, out: Path | None) -> None:
    text = export_graph(app.existing_vault(), fmt)
    if out is None:
        click.echo(text, nl=False)
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        emit({"format": fmt, "out": str(out), "bytes": len(text.encode("utf-8"))})


@main.group()
def validate() -> None:
    """Validation operations."""


@validate.command("run")
@click.option(
    "--stale-days",
    type=int,
    default=None,
    help="Days since last update after which `coverage: low` pages are flagged as stale. "
    "Default reads LLM_WIKI_STALE_DAYS env var or 30.",
)
@click.pass_obj
def validate_run(app: AppContext, stale_days: int | None) -> None:
    report = validate_vault(app.existing_vault(), stale_days=stale_days)
    emit(report)
    if not report["ok"]:
        raise SystemExit(1)


@main.group()
def migrate() -> None:
    """One-shot migration helpers."""


@migrate.command(
    "notion-preprocessed",
    help=(
        "Migrate a Notion export that has already been preprocessed (slugified "
        "filenames + per-page YAML frontmatter). Use `notion-raw` for a fresh "
        "export straight out of Notion."
    ),
)
@click.option("--apply/--no-apply", default=False, help="Write changes (default is dry-run).")
@click.option(
    "--include-orphans/--no-include-orphans",
    default=False,
    help="Also migrate pages without frontmatter (e.g. Notion sub-page attachments), "
    "inheriting tags from their parent page.",
)
@click.option(
    "--prefix-by-folder/--no-prefix-by-folder",
    default=False,
    help="Derive page ids as '<first-folder>/<slug>' instead of '<slug>' alone, "
    "to avoid collisions between same-stem files in different folders.",
)
@click.option(
    "--dedupe/--no-dedupe",
    default=False,
    help="After migrating, merge near-duplicate pages (delete + alias) and disambiguate "
    "remaining same-title pages by appending filename or parent suffix.",
)
@click.option(
    "--dedupe-threshold",
    type=float,
    default=0.9,
    show_default=True,
    help="Body-similarity threshold used by --dedupe.",
)
@click.pass_obj
def migrate_notion_preprocessed_cmd(
    app: AppContext,
    apply: bool,
    include_orphans: bool,
    prefix_by_folder: bool,
    dedupe: bool,
    dedupe_threshold: float,
) -> None:
    emit(
        migrate_notion(
            app.existing_vault(),
            apply_changes=apply,
            include_orphans=include_orphans,
            prefix_by_folder=prefix_by_folder,
            dedupe=dedupe,
            dedupe_threshold=dedupe_threshold,
        )
    )


# Back-compat alias so the original `migrate notion` call site keeps working.
migrate.add_command(migrate_notion_preprocessed_cmd, name="notion")


@migrate.command("notion-raw")
@click.option(
    "--source",
    "source_root",
    type=click.Path(path_type=Path, file_okay=False, exists=True),
    required=True,
    help="Path to the unzipped Notion export directory.",
)
@click.option("--apply/--no-apply", default=False, help="Write canonical pages (default is dry-run).")
@click.option(
    "--limit",
    type=int,
    default=None,
    help="Process at most N source files (useful for previews and iteration).",
)
@click.option(
    "--model",
    default=None,
    help="Anthropic model id override (default: claude-haiku-4-5-20251001).",
)
@click.option(
    "--resume/--no-resume",
    default=True,
    help="Resume from .llm-wiki/notion_state.json if present (default: on).",
)
@click.option(
    "--exclude",
    "excludes",
    multiple=True,
    metavar="GLOB",
    help="Skip source paths matching this glob (relative to --source). "
    "Repeat for multiple patterns, e.g. --exclude 'MAIN HQ/*' --exclude 'Untitled*.md'.",
)
@click.option(
    "--rewrite",
    is_flag=True,
    default=False,
    help="Before applying, delete previously written canonical pages and clear "
    "their `output_path` records. Useful for re-flowing the vault after a "
    "body-composition fix without re-spending LLM tokens.",
)
@click.pass_obj
def migrate_notion_raw_cmd(
    app: AppContext,
    source_root: Path,
    apply: bool,
    limit: int | None,
    model: str | None,
    resume: bool,
    excludes: tuple[str, ...],
    rewrite: bool,
) -> None:
    """Migrate a raw Notion 'Markdown & CSV' export into the vault."""

    emit(
        migrate_notion_raw(
            vault=app.existing_vault(),
            source_root=source_root,
            apply_changes=apply,
            limit=limit,
            model=model,
            resume=resume,
            exclude_patterns=list(excludes),
            rewrite=rewrite,
        )
    )


@main.group()
def review() -> None:
    """Deep review operations."""


@review.command("duplicates")
@click.option("--apply/--no-apply", default=False, help="Delete near-duplicate pages and alias their ids on the kept page.")
@click.option(
    "--threshold",
    type=float,
    default=0.9,
    show_default=True,
    help="Body-similarity threshold (0..1) at which two same-title pages are treated as duplicates.",
)
@click.pass_obj
def review_duplicates_cmd(app: AppContext, apply: bool, threshold: float) -> None:
    vault = app.existing_vault()
    if apply:
        emit(apply_duplicate_fixes(vault, threshold=threshold))
    else:
        emit(find_duplicate_groups(vault, threshold=threshold))


@main.command("ui")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8765, show_default=True, type=int)
@click.option("--open-browser/--no-open-browser", default=True, show_default=True)
@click.pass_obj
def ui_cmd(app: AppContext, host: str, port: int, open_browser: bool) -> None:
    """Launch the browser UI against the vault.

    Install UI deps first: ``pip install llm-wiki[ui]``.
    """

    try:
        from .ui.server import run_server
    except ImportError as exc:
        raise click.ClickException(
            f"UI dependencies are not installed. Run `pip install llm-wiki[ui]`. ({exc})"
        ) from exc
    run_server(
        vault=app.existing_vault(),
        host=host,
        port=port,
        open_browser=open_browser,
    )


@review.command("run")
@click.option("--apply/--no-apply", default=False, help="Apply safe structural fixes during review.")
@click.option(
    "--dry-run/--no-dry-run",
    default=False,
    help="Compute the actions that --apply would take, but do not write files or checkpoint git.",
)
@click.pass_obj
def review_run(app: AppContext, apply: bool, dry_run: bool) -> None:
    if apply and dry_run:
        raise click.ClickException("--apply and --dry-run are mutually exclusive.")
    try:
        emit(run_review(app.existing_vault(), apply_changes=apply, dry_run=dry_run))
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc
