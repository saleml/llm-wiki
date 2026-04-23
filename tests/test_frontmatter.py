from __future__ import annotations

from pathlib import Path

from llm_wiki.frontmatter import load_page, render_markdown


def test_render_markdown_skips_empty_metadata() -> None:
    # Empty metadata should not emit `---\n{}\n---` delimiters.
    out = render_markdown({}, "# Heading\n\nBody.")
    assert "---" not in out
    assert out.startswith("# Heading")


def test_render_markdown_empty_metadata_roundtrip(tmp_path: Path) -> None:
    # Writing an orphan-shape page must leave it without frontmatter,
    # so load_page on a second pass still reports has_frontmatter=False.
    path = tmp_path / "orphan.md"
    path.write_text(render_markdown({}, "# Just a heading\n\nSome text.\n"), encoding="utf-8")
    page = load_page(path)
    assert page.has_frontmatter is False
    assert page.metadata == {}
    assert "# Just a heading" in page.body


def test_render_markdown_with_metadata_emits_frontmatter() -> None:
    out = render_markdown({"id": "a", "title": "A"}, "Body")
    assert out.startswith("---\n")
    assert "id: a" in out
    assert "title: A" in out
    assert out.rstrip().endswith("Body")
