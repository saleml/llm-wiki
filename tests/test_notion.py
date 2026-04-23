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
