from __future__ import annotations

import json
import subprocess
from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main


def write_page(path: Path, *, page_id: str, title: str, tags: list[str], body: str) -> None:
    text = (
        "---\n"
        f'id: "{page_id}"\n'
        f'title: "{title}"\n'
        f"tags: {json.dumps(tags)}\n"
        "---\n\n"
        f"# {title}\n\n{body.strip()}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def init_git(path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=path, check=True)


def setup_tag_similar_vault(tmp_path: Path, *, tag_sep: str) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    topic_tag = f"topic{tag_sep}kg"
    write_page(
        tmp_path / "a.md",
        page_id="a",
        title="A",
        tags=[topic_tag, f"kind{tag_sep}concept"],
        body="## Summary\nA summary.",
    )
    write_page(
        tmp_path / "b.md",
        page_id="b",
        title="B",
        tags=[topic_tag, f"kind{tag_sep}concept"],
        body="## Summary\nB summary.",
    )
    init_git(tmp_path)


def test_review_apply_suggests_related_for_slash_typed_tags(tmp_path: Path) -> None:
    setup_tag_similar_vault(tmp_path, tag_sep="/")
    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(tmp_path), "review", "run", "--apply"])
    assert result.exit_code == 0
    body_a = (tmp_path / "a.md").read_text(encoding="utf-8")
    body_b = (tmp_path / "b.md").read_text(encoding="utf-8")
    # topic/kg overlap should have produced a Related wikilink in both directions.
    assert "[[b" in body_a
    assert "[[a" in body_b


def test_review_apply_still_works_for_colon_typed_tags(tmp_path: Path) -> None:
    setup_tag_similar_vault(tmp_path, tag_sep=":")
    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(tmp_path), "review", "run", "--apply"])
    assert result.exit_code == 0
    body_a = (tmp_path / "a.md").read_text(encoding="utf-8")
    assert "[[b" in body_a


def test_review_dry_run_does_not_write_or_commit(tmp_path: Path) -> None:
    setup_tag_similar_vault(tmp_path, tag_sep="/")
    runner = CliRunner()
    before_a = (tmp_path / "a.md").read_text(encoding="utf-8")
    result = runner.invoke(main, ["--vault", str(tmp_path), "review", "run", "--dry-run"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["dry_run"] is True
    assert isinstance(payload["would_apply_actions"], list)
    # files unchanged
    after_a = (tmp_path / "a.md").read_text(encoding="utf-8")
    assert before_a == after_a
    # no commits created
    log = subprocess.run(
        ["git", "log", "--oneline"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "llm-wiki review" not in log.stdout


def test_review_apply_and_dry_run_are_mutually_exclusive(tmp_path: Path) -> None:
    setup_tag_similar_vault(tmp_path, tag_sep="/")
    runner = CliRunner()
    result = runner.invoke(
        main,
        ["--vault", str(tmp_path), "review", "run", "--apply", "--dry-run"],
    )
    assert result.exit_code != 0
    assert "mutually exclusive" in result.output
