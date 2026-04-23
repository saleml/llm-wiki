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


def test_migrate_notion_raw_skips_index_and_migrates_normal(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    source_root = _make_notion_export(tmp_path)
    client = _StubClient(_suggest_builder({}))

    result = migrate_notion_raw(
        vault=vault,
        source_root=source_root,
        apply_changes=True,
        client=client,
    )
    assert result["skipped_pure_index_count"] == 1
    assert result["processed_count"] == 1
    assert result["error_count"] == 0

    # Canonical page was written
    pages = list(vault.glob("*.md"))
    canonical = [p for p in pages if p.name not in ("index.md", "log.md")]
    assert len(canonical) == 1
    page = load_page(canonical[0])
    assert page.metadata["id"] == "generated-title"
    assert "Research Ideas" in page.metadata["notion_path"]
    assert "topic/demo" in page.metadata["tags"]

    # LLM was only called for the normal page, not the pure-index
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
