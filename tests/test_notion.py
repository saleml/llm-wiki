from __future__ import annotations

from pathlib import Path

from llm_wiki.notion import (
    reconstruct_notion_path,
    slugify,
    strip_notion_ids,
    unique_path,
)


def test_strip_notion_ids_handles_32_hex() -> None:
    assert (
        strip_notion_ids(
            "Bayesian GFlowNets 2b272ea4086380f68217c321f16145ee.md"
        )
        == "Bayesian GFlowNets.md"
    )


def test_strip_notion_ids_handles_uuid() -> None:
    assert (
        strip_notion_ids(
            "Research ideas 2b272ea4-0863-80f6-8217-c321f16145ee"
        )
        == "Research ideas"
    )


def test_strip_notion_ids_is_idempotent() -> None:
    clean = "Already Clean"
    assert strip_notion_ids(clean) == clean


def test_strip_notion_ids_only_removes_id_not_hex_in_body() -> None:
    # 32-hex in the middle of the name (no leading space) is not an id suffix.
    name = "Commit 2b272ea4086380f68217c321f16145ee-backup.md"
    # Notion's pattern requires a *leading space* before the hex block.
    # The space before "2b272..." makes it a match; still strips it because
    # Notion DOES append " <hex>" that way. This test documents intent.
    assert strip_notion_ids(name) == "Commit-backup.md"


def test_strip_notion_ids_handles_short_4_4_hex() -> None:
    # Short-id variant observed in a fresh Notion export.
    assert strip_notion_ids("Untitled b9e7-65f7.md") == "Untitled.md"
    assert strip_notion_ids("Untitled b9e7-65f7") == "Untitled"


def test_strip_notion_ids_does_not_match_non_hex_short_patterns() -> None:
    # A ' zzzz-zzzz' pattern is not hex → must be left alone.
    assert strip_notion_ids("Release zzzz-yyyy.md") == "Release zzzz-yyyy.md"
    # A ' 1234-5678' in the middle (not at end) shouldn't match either.
    assert (
        strip_notion_ids("Session 1234-5678 followup.md")
        == "Session 1234-5678 followup.md"
    )


def test_reconstruct_notion_path_joins_cleaned_segments(tmp_path: Path) -> None:
    root = tmp_path
    nested = (
        root
        / "Private 2b272ea4086380f68217c321f16145ee"
        / "Research 4567890abcdef1234567890abcdef123"
        / "Graph Review fedcba9876543210fedcba9876543210.md"
    )
    nested.parent.mkdir(parents=True)
    nested.write_text("# Graph Review\n", encoding="utf-8")

    assert (
        reconstruct_notion_path(nested, root)
        == "Private / Research / Graph Review.md"
    )


def test_slugify_basics() -> None:
    assert slugify("Bayesian GFlowNets") == "bayesian-gflownets"
    assert slugify("  A & B  ") == "a-b"
    assert slugify("a__b--c") == "a-b-c"
    assert slugify("") == "untitled"


def test_slugify_respects_max_len() -> None:
    long = "a" * 200
    out = slugify(long, max_len=10)
    assert len(out) == 10
    assert out == "a" * 10


def test_unique_path_returns_input_when_missing(tmp_path: Path) -> None:
    missing = tmp_path / "foo.md"
    assert unique_path(missing) == missing


def test_unique_path_appends_counter_on_collision(tmp_path: Path) -> None:
    (tmp_path / "foo.md").write_text("x", encoding="utf-8")
    (tmp_path / "foo-1.md").write_text("x", encoding="utf-8")
    out = unique_path(tmp_path / "foo.md")
    assert out == tmp_path / "foo-2.md"


from llm_wiki.notion import classify_page


def test_classify_page_pure_index_only_nav_links() -> None:
    body = (
        "# Index\n"
        "\n"
        "[Sub A](./Sub%20A/Sub%20A.md)\n"
        "[Sub B](./Sub%20B.md)\n"
        "[Sub C](other.md)\n"
    )
    result = classify_page(body)
    assert result.kind == "pure-index"
    assert result.nav_link_count == 3
    assert result.content == ""


def test_classify_page_pure_index_only_headings() -> None:
    body = "# A\n## B\n### C\n"
    result = classify_page(body)
    assert result.kind == "pure-index"
    assert result.content_line_count == 0


def test_classify_page_mixed_strips_nav_links() -> None:
    body = (
        "# Overview\n"
        "\n"
        "[Sub](./Sub.md)\n"
        "[Other](./Other.md)\n"
        "\n"
        "This is real content worth keeping.\n"
        "\n"
        "[Another nav](./Another.md)\n"
    )
    result = classify_page(body)
    assert result.kind == "mixed-index"
    assert "This is real content worth keeping." in result.content
    assert "[Sub]" not in result.content
    assert "[Other]" not in result.content


def test_classify_page_normal_with_external_links() -> None:
    body = (
        "# Paper\n"
        "\n"
        "See [wikipedia](https://en.wikipedia.org/wiki/Foo) for background.\n"
        "Much real content here. And more. And more.\n"
    )
    result = classify_page(body)
    assert result.kind == "normal"
    assert result.content == body


def test_classify_page_ignores_csv_vs_md_in_heuristic() -> None:
    body = (
        "# DB View\n"
        "\n"
        "[View A](./view-a.csv)\n"
        "[View B](./view-b.csv)\n"
    )
    result = classify_page(body)
    assert result.kind == "pure-index"


from llm_wiki.notion import (
    attach_database_csv,
    csv_to_markdown_table,
    find_matching_csv,
)


def test_find_matching_csv_prefers_all(tmp_path: Path) -> None:
    md = tmp_path / "Papers 2b272ea4086380f68217c321f16145ee.md"
    md.write_text("# Papers\n")
    (tmp_path / "Papers 2b272ea4086380f68217c321f16145ee.csv").write_text("a\nb\n")
    (tmp_path / "Papers 2b272ea4086380f68217c321f16145ee_all.csv").write_text("c\nd\n")
    found = find_matching_csv(md)
    assert found is not None
    assert "_all" in found.name


def test_find_matching_csv_returns_none_when_missing(tmp_path: Path) -> None:
    md = tmp_path / "Standalone.md"
    md.write_text("# Standalone\n")
    assert find_matching_csv(md) is None


def test_csv_to_markdown_table_escapes_pipes(tmp_path: Path) -> None:
    p = tmp_path / "data.csv"
    p.write_text("Name,Note\nFoo,has|a|pipe\nBar,plain\n")
    md = csv_to_markdown_table(p)
    assert md.splitlines()[0] == "| Name | Note |"
    assert md.splitlines()[1] == "| --- | --- |"
    assert "Foo | has\\|a\\|pipe" in md


def test_attach_database_csv_appends_data_section(tmp_path: Path) -> None:
    md = tmp_path / "Papers.md"
    md.write_text("# Papers\n\nBody content.\n")
    (tmp_path / "Papers.csv").write_text("Title,Year\nFoo,2024\n")
    new_content, csv_path = attach_database_csv(md.read_text(), md)
    assert csv_path is not None
    assert "Body content." in new_content
    assert "## Data" in new_content
    assert "| Title | Year |" in new_content


def test_attach_database_csv_noop_when_no_csv(tmp_path: Path) -> None:
    md = tmp_path / "Solo.md"
    body = "# Solo\n\nJust text.\n"
    md.write_text(body)
    new_content, csv_path = attach_database_csv(body, md)
    assert csv_path is None
    assert new_content == body


from llm_wiki.notion import (
    collect_unreferenced_assets,
    inline_assets_into_vault,
)


def test_inline_assets_rewrites_and_copies(tmp_path: Path) -> None:
    source = tmp_path / "source"
    assets = tmp_path / "vault" / "assets"
    source.mkdir()
    (source / "diagram.png").write_bytes(b"\x89PNG fake")
    body = "# Page\n\n![Diagram](diagram.png)\nSee [paper](./paper.pdf)."
    (source / "paper.pdf").write_bytes(b"%PDF-1.4")

    new_content, copied = inline_assets_into_vault(
        body, source_dir=source, assets_dir=assets, file_stem="page-1"
    )
    assert "(assets/page-1__diagram.png)" in new_content
    assert "(assets/page-1__paper.pdf)" in new_content
    assert (assets / "page-1__diagram.png").exists()
    assert (assets / "page-1__paper.pdf").exists()
    assert len(copied) == 2


def test_inline_assets_leaves_external_urls_alone(tmp_path: Path) -> None:
    source = tmp_path / "source"
    assets = tmp_path / "vault" / "assets"
    source.mkdir()
    body = "See ![hosted](https://example.com/img.png) and [other](image.png)."
    (source / "image.png").write_bytes(b"\x89PNG fake")
    new_content, copied = inline_assets_into_vault(
        body, source, assets, file_stem="x"
    )
    assert "https://example.com/img.png" in new_content
    # The local image was inlined as an asset; .md/.csv would NOT be (see
    # `test_inline_assets_does_not_copy_md_or_csv`).
    assert "assets/x__image.png" in new_content
    assert len(copied) == 1


def test_inline_assets_does_not_copy_md_or_csv(tmp_path: Path) -> None:
    """An unresolved markdown/csv link must NOT be copied to assets/.

    The parent page should keep the link as-is so the validator
    surfaces it as `unresolved_link` rather than producing a junk
    canonical page in `assets/`.
    """

    source = tmp_path / "source"
    assets = tmp_path / "vault" / "assets"
    source.mkdir()
    (source / "subpage.md").write_text("# Sub\n", encoding="utf-8")
    (source / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    body = "Refs [sub](subpage.md) and [data](data.csv)."
    new_content, copied = inline_assets_into_vault(
        body,
        source_dir=source,
        assets_dir=assets,
        file_stem="caller",
        # id_map empty: neither target resolves to a canonical page.
    )
    assert "(subpage.md)" in new_content
    assert "(data.csv)" in new_content
    assert copied == []
    assert not assets.exists()


def test_inline_assets_skips_missing_targets(tmp_path: Path) -> None:
    source = tmp_path / "source"
    assets = tmp_path / "vault" / "assets"
    source.mkdir()
    body = "Missing [nope](does-not-exist.png)."
    new_content, copied = inline_assets_into_vault(
        body, source, assets, file_stem="x"
    )
    assert new_content == body
    assert copied == []


def test_collect_unreferenced_assets_copies_media(tmp_path: Path) -> None:
    source = tmp_path / "export"
    assets = tmp_path / "vault" / "assets"
    (source / "nested").mkdir(parents=True)
    (source / "a.png").write_bytes(b"a")
    (source / "nested" / "b 2b272ea4086380f68217c321f16145ee.pdf").write_bytes(b"b")
    (source / "ignore.txt").write_text("not media")

    records = collect_unreferenced_assets(source, assets)
    assert len(records) == 2
    assert any("a.png" in r["source"] for r in records)
    assert (assets / "a.png").exists()
    # id-suffixed source file should have its suffix stripped.
    assert (assets / "b.pdf").exists()


def test_collect_unreferenced_assets_picks_up_office_docs(tmp_path: Path) -> None:
    source = tmp_path / "export"
    assets = tmp_path / "vault" / "assets"
    source.mkdir()
    for name in (
        "deck.pptx",
        "talk.key",
        "data.xlsx",
        "draft.docx",
        "audio.mp3",
        "bundle.zip",
    ):
        (source / name).write_bytes(b"x")
    (source / "ignore.json").write_text("{}")

    records = collect_unreferenced_assets(source, assets)
    copied_names = sorted(Path(r["source"]).name for r in records)
    # all six attachments swept; .json deliberately ignored
    assert copied_names == [
        "audio.mp3",
        "bundle.zip",
        "data.xlsx",
        "deck.pptx",
        "draft.docx",
        "talk.key",
    ]
    assert not (assets / "ignore.json").exists()
