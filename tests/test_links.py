from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main
from llm_wiki.frontmatter import load_page


def _init_vault(tmp_path: Path) -> None:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])


def _page_with_link(path: Path, *, page_id: str, target: str) -> None:
    path.write_text(
        "---\n"
        f'id: "{page_id}"\n'
        f'title: "{page_id}"\n'
        f'tags: ["topic/test"]\n'
        "---\n\n"
        f"# {page_id}\n\n"
        f"Body with [[{target}]] reference.\n",
        encoding="utf-8",
    )


def test_fix_dangling_reports_unresolved_targets(tmp_path: Path) -> None:
    _init_vault(tmp_path)
    _page_with_link(tmp_path / "a.md", page_id="a", target="missing-target")
    _page_with_link(tmp_path / "b.md", page_id="b", target="missing-target")

    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(tmp_path), "links", "fix-dangling"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["dangling_count"] == 1
    assert payload["dangling"][0]["target"] == "missing-target"
    assert payload["dangling"][0]["count"] == 2


def test_fix_dangling_create_stubs_makes_alias_pages(tmp_path: Path) -> None:
    _init_vault(tmp_path)
    _page_with_link(tmp_path / "a.md", page_id="a", target="Dataset Ideas")

    runner = CliRunner()
    result = runner.invoke(
        main,
        ["--vault", str(tmp_path), "links", "fix-dangling", "--create-stubs"],
    )
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["stubs_created_count"] == 1
    stub_rel = payload["created_stubs"][0]["stub_path"]
    stub_page = load_page(tmp_path / stub_rel)
    assert stub_page.metadata["id"] == "dataset-ideas"
    assert stub_page.metadata["title"] == "Dataset Ideas"
    assert "Dataset Ideas" in stub_page.metadata["aliases"]
    # After stubbing, `validate run` should not flag the link as unresolved.
    val = runner.invoke(main, ["--vault", str(tmp_path), "validate", "run"])
    val_payload = json.loads(val.output)
    assert all(
        f["type"] != "unresolved_link" for f in val_payload["findings"]
    ), val_payload


def test_fix_dangling_create_stubs_is_idempotent(tmp_path: Path) -> None:
    _init_vault(tmp_path)
    _page_with_link(tmp_path / "a.md", page_id="a", target="foo")

    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "links", "fix-dangling", "--create-stubs"])
    result = runner.invoke(
        main, ["--vault", str(tmp_path), "links", "fix-dangling", "--create-stubs"]
    )
    payload = json.loads(result.output)
    # Stub exists already; no new stubs needed.
    assert payload["dangling_count"] == 0
    assert payload["stubs_created_count"] == 0
