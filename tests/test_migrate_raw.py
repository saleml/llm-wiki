from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from click.testing import CliRunner

from llm_wiki.cli import main
from llm_wiki.frontmatter import load_page
from llm_wiki.migrate_raw import migrate_notion_raw


class _StubResponse:
    def __init__(self, text: str) -> None:
        self.content = [SimpleNamespace(text=text)]


class _StubClient:
    def __init__(self, builder) -> None:
        self._builder = builder
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return _StubResponse(self._builder(kwargs))


def _suggest_builder(suggest):
    def _build(kwargs):
        # echo a minimal JSON suggestion derived from the prompt
        prompt = kwargs["messages"][0]["content"]
        title = "Generated Title"
        if "Research" in prompt:
            title = "Research Page"
        return json.dumps(
            {
                "filename": "generated-title",
                "title": title,
                "description": "desc",
                "summary": "Summary line.",
                "tags": ["topic/demo", "kind/concept"],
            }
        )

    return _build


def _make_notion_export(tmp_path: Path) -> Path:
    """Build a miniature raw Notion export shape for testing."""

    root = tmp_path / "export"
    (root / "Private 2b272ea4086380f68217c321f16145ee").mkdir(parents=True)
    # A normal page with a nested subfolder
    normal_md = (
        root
        / "Private 2b272ea4086380f68217c321f16145ee"
        / "Research Ideas fedcba9876543210fedcba9876543210.md"
    )
    normal_md.write_text(
        "# Research Ideas\n\nBody content about bayesian methods.\n",
        encoding="utf-8",
    )

    # A pure-index parent page referencing one subpage
    index_md = (
        root / "Top Overview abcdef0123456789abcdef0123456789.md"
    )
    index_md.write_text(
        "# Overview\n\n[Research Ideas](./Private%202b272ea4086380f68217c321f16145ee/Research%20Ideas%20fedcba9876543210fedcba9876543210.md)\n",
        encoding="utf-8",
    )
    return root


def _init_vault(tmp_path: Path) -> Path:
    runner = CliRunner()
    vault = tmp_path / "vault"
    vault.mkdir()
    runner.invoke(main, ["--vault", str(vault), "vault", "init"])
    return vault


def test_migrate_notion_raw_migrates_normal_and_turns_index_into_hub(
    tmp_path: Path,
) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_notion_export(tmp_path)
    client = _StubClient(_suggest_builder({}))

    result = migrate_notion_raw(
        vault=vault,
        source_root=source_root,
        apply_changes=True,
        client=client,
    )
    # The pure-index "Top Overview" is preserved as a hub now (not skipped).
    assert result["skipped_pure_index_count"] == 0
    assert result["processed_count"] == 2  # hub + normal
    assert result["error_count"] == 0

    pages = list(vault.glob("*.md"))
    canonical = sorted(
        p for p in pages if p.name not in ("index.md", "log.md")
    )
    assert len(canonical) == 2
    # Normal page
    normal = next(p for p in canonical if p.name == "generated-title.md")
    page = load_page(normal)
    assert "Research Ideas" in page.metadata["notion_path"]
    assert "topic/demo" in page.metadata["tags"]
    # Hub page
    hub = next(p for p in canonical if p.name == "top-overview.md")
    hub_page = load_page(hub)
    assert "type/hub" in hub_page.metadata["tags"]
    assert "[[generated-title" in hub_page.body  # wikilink to the child

    # LLM was called only for the normal page, not the hub.
    assert len(client.calls) == 1


def test_migrate_notion_raw_dry_run_writes_nothing(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_notion_export(tmp_path)
    client = _StubClient(_suggest_builder({}))

    result = migrate_notion_raw(
        vault=vault,
        source_root=source_root,
        apply_changes=False,
        client=client,
    )
    assert result["dry_run"] is True
    # No canonical markdown pages were written.
    pages = list(vault.glob("*.md"))
    canonical = [p for p in pages if p.name not in ("index.md", "log.md")]
    assert canonical == []
    # The CSV report is written only on --apply.
    assert not (vault / ".llm-wiki" / "notion_report.csv").exists()
    # The plan IS persisted so a follow-up run can skip the LLM.
    state_path = vault / ".llm-wiki" / "notion_state.json"
    assert state_path.exists()
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["version"] == 2
    assert state["plan"]


def test_migrate_notion_raw_is_resumable(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_notion_export(tmp_path)
    client = _StubClient(_suggest_builder({}))

    # First run migrates everything.
    migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=True, client=client
    )
    canonical_before = {p.name for p in vault.glob("*.md")}

    # Second run should be a no-op thanks to state file.
    client2 = _StubClient(_suggest_builder({}))
    result = migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=True, client=client2
    )
    assert result["processed_count"] + result["skipped_pure_index_count"] == 2
    # The LLM was not called again
    assert client2.calls == []
    canonical_after = {p.name for p in vault.glob("*.md")}
    assert canonical_after == canonical_before


def test_migrate_notion_raw_writes_csv_report(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_notion_export(tmp_path)
    client = _StubClient(_suggest_builder({}))

    migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=True, client=client
    )
    report = vault / ".llm-wiki" / "notion_report.csv"
    assert report.exists()
    text = report.read_text(encoding="utf-8")
    assert "source,notion_path" in text
    assert "Research Ideas" in text


def _make_export_with_internal_links(tmp_path: Path) -> Path:
    """Three pages: a parent that links to children, and two children."""

    root = tmp_path / "export"
    root.mkdir()
    (root / "Research 2b272ea4086380f68217c321f16145ee").mkdir()

    parent = root / "Research 2b272ea4086380f68217c321f16145ee.md"
    parent.write_text(
        "# Research\n\n"
        "Main research notes. See also "
        "[Methods](Research%202b272ea4086380f68217c321f16145ee/Methods%20abcdef1234567890abcdef1234567890.md) "
        "and [Datasets](Research%202b272ea4086380f68217c321f16145ee/Datasets%20fedcba9876543210fedcba9876543210.md).\n",
        encoding="utf-8",
    )
    (root / "Research 2b272ea4086380f68217c321f16145ee" / "Methods abcdef1234567890abcdef1234567890.md").write_text(
        "# Methods\n\nBody of methods page.\n",
        encoding="utf-8",
    )
    (root / "Research 2b272ea4086380f68217c321f16145ee" / "Datasets fedcba9876543210fedcba9876543210.md").write_text(
        "# Datasets\n\nBody of datasets page.\n",
        encoding="utf-8",
    )
    return root


def test_migrate_notion_raw_rewrites_internal_links_as_wikilinks(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_export_with_internal_links(tmp_path)

    # Response builder that returns stable ids matching the H1 of each page
    # so the id-map is predictable.
    def _builder(kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "Research\n" in prompt:
            fname = "research"
            title = "Research"
        elif "Methods" in prompt:
            fname = "methods"
            title = "Methods"
        elif "Datasets" in prompt:
            fname = "datasets"
            title = "Datasets"
        else:
            fname = "misc"
            title = "Misc"
        return json.dumps(
            {
                "filename": fname,
                "title": title,
                "description": title,
                "summary": f"Summary of {title}.",
                "tags": ["topic/research"],
            }
        )

    client = _StubClient(_builder)

    migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=True, client=client
    )
    parent_body = (vault / "research.md").read_text(encoding="utf-8")
    # Internal .md links were rewritten as wikilinks, not inlined as assets.
    assert "[[methods|Methods]]" in parent_body or "[[methods]]" in parent_body
    assert "[[datasets|Datasets]]" in parent_body or "[[datasets]]" in parent_body
    # Nothing under assets/ from this page — there are no non-md attachments.
    assets_dir = vault / "assets"
    if assets_dir.exists():
        leftover = [p for p in assets_dir.iterdir() if p.name.startswith("research__")]
        assert leftover == []


def test_inline_assets_wikilink_mode_preserves_fragment(tmp_path: Path) -> None:
    from llm_wiki.notion import inline_assets_into_vault

    source_root = tmp_path / "src"
    source_root.mkdir()
    (source_root / "Target.md").write_text("# T\n", encoding="utf-8")

    target_path = (source_root / "Target.md").resolve()
    id_map = {target_path: "target-page"}
    body = "See [this section](./Target.md#Methods)."
    new_content, copied = inline_assets_into_vault(
        body,
        source_dir=source_root,
        assets_dir=tmp_path / "vault" / "assets",
        file_stem="caller",
        id_map=id_map,
        source_root=source_root,
    )
    assert "[[target-page#Methods|this section]]" in new_content
    assert copied == []


def _make_hub_export(tmp_path: Path) -> Path:
    """Parent = pure nav-link page; two children with real content."""

    root = tmp_path / "hub-export"
    root.mkdir()
    (root / "Projects a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4").mkdir()

    parent = root / "Projects a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4.md"
    parent.write_text(
        "# Projects\n\n"
        "[Alpha](Projects%20a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4/Alpha%20aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.md)\n\n"
        "[Beta](Projects%20a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4/Beta%20bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.md)\n",
        encoding="utf-8",
    )
    (root / "Projects a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4" / "Alpha aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.md").write_text(
        "# Alpha\n\nBody of alpha project.\n",
        encoding="utf-8",
    )
    (root / "Projects a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4" / "Beta bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.md").write_text(
        "# Beta\n\nBody of beta project.\n",
        encoding="utf-8",
    )
    return root


def test_migrate_notion_raw_preserves_hubs(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_hub_export(tmp_path)

    def _builder(kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "Alpha" in prompt and "# Alpha" in prompt:
            name = "alpha"
        else:
            name = "beta"
        return json.dumps(
            {
                "filename": name,
                "title": name.title(),
                "description": name,
                "summary": f"Summary of {name}.",
                "tags": ["topic/test"],
            }
        )

    client = _StubClient(_builder)
    result = migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=True, client=client
    )
    # Hub 'Projects' is NOT skipped; it becomes a canonical page.
    assert result["processed_count"] >= 3  # parent hub + 2 children
    hub_path = vault / "projects.md"
    assert hub_path.exists()
    hub_body = hub_path.read_text(encoding="utf-8")
    # Contains a Related section with wikilinks to the migrated children.
    assert "## Related" in hub_body
    assert "[[alpha|Alpha]]" in hub_body or "[[alpha]]" in hub_body
    assert "[[beta|Beta]]" in hub_body or "[[beta]]" in hub_body
    # Has the type/hub tag.
    from llm_wiki.frontmatter import load_page
    hub_page = load_page(hub_path)
    assert "type/hub" in hub_page.metadata["tags"]
    # LLM was called only for the two content children (not the hub).
    assert len(client.calls) == 2


def test_migrate_notion_raw_exclude_patterns_drop_matched_files(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_notion_export(tmp_path)
    # Seed a "MAIN HQ"-style placeholder.
    main_hq = source_root / "MAIN HQ 1234567890abcdef1234567890abcdef"
    main_hq.mkdir()
    (main_hq / "Teamspace Home 1234567890abcdef1234567890abcdef.md").write_text(
        "# Teamspace Home\n\nGive your team a place to…\n", encoding="utf-8"
    )
    client = _StubClient(_suggest_builder({}))
    result = migrate_notion_raw(
        vault=vault,
        source_root=source_root,
        apply_changes=True,
        client=client,
        exclude_patterns=["MAIN HQ*/**"],
    )
    # The MAIN-HQ page isn't in records.
    assert not any("Teamspace Home" in key for key in result["records"].keys())


def test_migrate_notion_raw_skips_empty_untitled_stub(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = tmp_path / "export"
    source_root.mkdir()
    (source_root / "Untitled b9e7-65f7.md").write_text("# Untitled\n", encoding="utf-8")
    client = _StubClient(_suggest_builder({}))
    result = migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=True, client=client
    )
    # The empty stub is classified pure-index with zero nav links → skipped.
    assert result["processed_count"] == 0
    assert result["skipped_pure_index_count"] == 1
    # LLM was not called.
    assert client.calls == []


def test_migrate_notion_raw_adds_parent_tag_for_children(tmp_path: Path) -> None:
    """Each child page gets a `parent/<parent-id>` tag + `parent:` field
    pointing at its Notion-folder parent."""

    vault = _init_vault(tmp_path)
    src = tmp_path / "export"
    src.mkdir()
    (src / "Misc 03b274fee1914c0588444ea1da7da999").mkdir()
    (src / "Misc 03b274fee1914c0588444ea1da7da999.md").write_text(
        "# Misc\n\n[Blitz](Misc%2003b274fee1914c0588444ea1da7da999/Blitz%205b9c5b88416141c1ab524d40ce21441c.md)\n",
        encoding="utf-8",
    )
    (src / "Misc 03b274fee1914c0588444ea1da7da999" / "Blitz 5b9c5b88416141c1ab524d40ce21441c.md").write_text(
        "# Blitz\n\nReal child content.\n",
        encoding="utf-8",
    )

    def _builder(_):
        return json.dumps({
            "filename": "blitz",
            "title": "Blitz",
            "description": "",
            "summary": "",
            "tags": ["topic/test"],
        })

    client = _StubClient(_builder)
    migrate_notion_raw(
        vault=vault, source_root=src, apply_changes=True, client=client
    )

    blitz = load_page(vault / "blitz.md")
    assert "parent/misc" in blitz.metadata["tags"]
    # Frontmatter `parent` is written in Obsidian's wikilink syntax so the
    # property panel renders it as a clickable Link.
    assert blitz.metadata.get("parent") == "[[misc]]"


def test_rewrite_pages_from_plan_clears_outputs_and_assets(tmp_path: Path) -> None:
    """rewrite=True wipes prior canonical outputs + assets/, then re-runs
    pass 2 with the new body composition. No LLM calls needed."""

    from llm_wiki.migrate_raw import rewrite_pages_from_plan

    vault = _init_vault(tmp_path)
    src = tmp_path / "export"
    src.mkdir()
    (src / "alpha.md").write_text("# Alpha\nbody\n", encoding="utf-8")

    client = _StubClient(_suggest_builder({}))
    migrate_notion_raw(
        vault=vault, source_root=src, apply_changes=True, client=client
    )
    assert (vault / "generated-title.md").exists()

    # Drop a fake asset to simulate post-migration accumulation.
    (vault / "assets").mkdir(exist_ok=True)
    (vault / "assets" / "stale.txt").write_text("stale", encoding="utf-8")

    # Rewrite-only re-run: no client, no env key.
    import os

    saved = os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        result = migrate_notion_raw(
            vault=vault,
            source_root=src,
            apply_changes=True,
            client=None,
            rewrite=True,
        )
    finally:
        if saved is not None:
            os.environ["ANTHROPIC_API_KEY"] = saved

    assert result["processed_count"] >= 1
    assert (vault / "generated-title.md").exists()
    # The stale asset is gone; assets/ was wiped before re-run.
    assert not (vault / "assets" / "stale.txt").exists()


def test_migrate_notion_raw_pass2_resume_works_without_client(tmp_path: Path) -> None:
    """A fully-planned vault can be re-applied without an Anthropic client.

    This guards the lazy-client construction: callers that only want to
    re-run pass 2 (e.g. after a tweak to the body composer) shouldn't need
    ANTHROPIC_API_KEY in the environment.
    """

    vault = _init_vault(tmp_path)
    src = tmp_path / "export"
    src.mkdir()
    (src / "p.md").write_text("# P\n\nbody\n", encoding="utf-8")

    # First run: planning + apply with the stub client.
    client = _StubClient(_suggest_builder({}))
    migrate_notion_raw(
        vault=vault, source_root=src, apply_changes=True, client=client
    )

    # Clear written outputs so pass 2 has to redo them.
    state_path = vault / ".llm-wiki" / "notion_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    for k in state["records"]:
        state["records"][k].pop("output_path", None)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    written_dir = vault / "p.md"
    if written_dir.exists():
        written_dir.unlink()

    # Re-run with NO client and no env key — should still write the page.
    import os

    saved = os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        result = migrate_notion_raw(
            vault=vault, source_root=src, apply_changes=True, client=None
        )
    finally:
        if saved is not None:
            os.environ["ANTHROPIC_API_KEY"] = saved
    assert result["processed_count"] >= 1
    assert (vault / "generated-title.md").exists() or (vault / "p.md").exists()


def test_migrate_notion_raw_does_not_emit_duplicate_h1(tmp_path: Path) -> None:
    """Ensure pass 2 strips the leading '# Title' from the original body
    so the canonical page doesn't end up with two H1 lines (the
    suggestion-title one + the body's own H1)."""

    vault = _init_vault(tmp_path)
    src = tmp_path / "export"
    src.mkdir()
    (src / "Page 2b272ea4086380f68217c321f16145ee.md").write_text(
        "# Source Page Title\n\nReal body content under the H1.\n",
        encoding="utf-8",
    )

    def _builder(_):
        return json.dumps({
            "filename": "page",
            "title": "Source Page Title",
            "description": "",
            "summary": "",
            "tags": [],
        })

    client = _StubClient(_builder)
    migrate_notion_raw(
        vault=vault, source_root=src, apply_changes=True, client=client
    )

    body = (vault / "page.md").read_text(encoding="utf-8")
    # Body part of the page (after frontmatter) should contain exactly one
    # '# Source Page Title' line, not two.
    body_part = body.split("---", 2)[-1]
    import re
    h1_count = len(re.findall(r"^# Source Page Title$", body_part, re.MULTILINE))
    assert h1_count == 1, f"expected 1 leading H1, found {h1_count}\n---\n{body_part}"
    assert "Real body content" in body_part


def test_migrate_notion_raw_preserves_child_wikilinks_on_mixed_index(
    tmp_path: Path,
) -> None:
    """A `mixed-index` parent (nav links + prose) must keep its child
    wikilinks in the written body so Obsidian shows backlinks on the
    children.  Earlier versions stripped the nav links before writing,
    leaving children with zero inbound references.
    """

    vault = _init_vault(tmp_path)
    src = tmp_path / "export"
    src.mkdir()
    (src / "Active 2b272ea4086380f68217c321f16145ee").mkdir()

    # Parent page: nav links + a real prose section. classify_page should
    # tag this `mixed-index`.
    parent = src / "Active 2b272ea4086380f68217c321f16145ee.md"
    parent.write_text(
        "# Active\n\n"
        "[Alpha](Active%202b272ea4086380f68217c321f16145ee/Alpha%20aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.md)\n\n"
        "[Beta](Active%202b272ea4086380f68217c321f16145ee/Beta%20bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.md)\n\n"
        "## Dormant Projects\n\n"
        "Some real content explaining dormant work — at least one\n"
        "non-nav line is required for mixed-index classification.\n",
        encoding="utf-8",
    )
    (src / "Active 2b272ea4086380f68217c321f16145ee" / "Alpha aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.md").write_text(
        "# Alpha\n\nReal content for Alpha.\n", encoding="utf-8"
    )
    (src / "Active 2b272ea4086380f68217c321f16145ee" / "Beta bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.md").write_text(
        "# Beta\n\nReal content for Beta.\n", encoding="utf-8"
    )

    def _builder(kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "Active" in prompt and "Dormant" in prompt:
            return json.dumps({
                "filename": "active",
                "title": "Active",
                "description": "active hub",
                "summary": "summary of active",
                "tags": ["topic/x"],
            })
        if "Alpha" in prompt:
            return json.dumps({
                "filename": "alpha", "title": "Alpha",
                "description": "", "summary": "", "tags": [],
            })
        return json.dumps({
            "filename": "beta", "title": "Beta",
            "description": "", "summary": "", "tags": [],
        })

    client = _StubClient(_builder)
    migrate_notion_raw(
        vault=vault, source_root=src, apply_changes=True, client=client
    )

    parent_body = (vault / "active.md").read_text(encoding="utf-8")
    # Both children must appear as wikilinks in the migrated parent body
    # (so their Obsidian backlinks pane shows the parent).
    assert "[[alpha|Alpha]]" in parent_body or "[[alpha]]" in parent_body
    assert "[[beta|Beta]]" in parent_body or "[[beta]]" in parent_body
    # The prose section is preserved too.
    assert "Dormant Projects" in parent_body


def test_migrate_notion_raw_persists_plan_across_runs(tmp_path: Path) -> None:
    """Plan pass's LLM work is not repeated on a subsequent dry-run."""

    vault = _init_vault(tmp_path)
    source_root = _make_notion_export(tmp_path)
    client = _StubClient(_suggest_builder({}))

    # First run: plan + write.
    migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=True, client=client
    )
    first_calls = len(client.calls)

    # Second dry-run: plan should be reused, so no new LLM calls.
    client2 = _StubClient(_suggest_builder({}))
    result = migrate_notion_raw(
        vault=vault, source_root=source_root, apply_changes=False, client=client2
    )
    assert client2.calls == []
    assert result["dry_run"] is True
    # And planned_count stays the same as first run.
    assert result["planned_count"] >= 1
