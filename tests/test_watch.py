from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main
from llm_wiki.ingest import drain_inbox, process_inbox_file


def _init_vault(tmp_path: Path) -> Path:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    return tmp_path


def test_drain_inbox_processes_supported_files_and_archives(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    inbox = vault / "_sources" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)

    (inbox / "note.md").write_text("# Note\n\nBody.\n", encoding="utf-8")
    (inbox / "ignored.bin").write_bytes(b"not-a-supported-suffix")

    outcomes = drain_inbox(vault, inbox)
    assert len(outcomes) == 1
    assert outcomes[0]["status"] == "ok"
    assert "ingested" in outcomes[0]

    # note.md archived; ignored.bin still sits in inbox.
    assert not (inbox / "note.md").exists()
    assert (inbox / "ignored.bin").exists()
    processed = list((inbox / ".processed").iterdir())
    assert len(processed) == 1
    assert processed[0].name.endswith("-note.md")


def test_drain_inbox_archives_failures_separately(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    inbox = vault / "_sources" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)

    # Pre-plant a conflicting stored file to force a hash-prefix collision.
    from llm_wiki.ingest import unique_source_path

    source = inbox / "paper.md"
    source.write_text("# Paper\n\nA.\n", encoding="utf-8")
    stored = unique_source_path(vault, source)
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_text("different content", encoding="utf-8")

    outcomes = drain_inbox(vault, inbox)
    assert len(outcomes) == 1
    assert outcomes[0]["status"] == "failed"
    failed = list((inbox / ".failed").iterdir())
    assert len(failed) == 1


def test_ingest_watch_once_drains_inbox_via_cli(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    inbox = vault / "_sources" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "a.md").write_text("# A\n\nA body.\n", encoding="utf-8")
    (inbox / "b.txt").write_text("plain body", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(vault), "ingest", "watch", "--once"])
    assert result.exit_code == 0
    # Two JSONL outcome lines.
    lines = [line for line in result.output.splitlines() if line.strip()]
    assert len(lines) == 2
    assert all('"status": "ok"' in line for line in lines)
    # Both files archived.
    assert not (inbox / "a.md").exists()
    assert not (inbox / "b.txt").exists()


def test_process_inbox_file_ignores_already_processed_directory(tmp_path: Path) -> None:
    vault = _init_vault(tmp_path)
    inbox = vault / "_sources" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / ".processed").mkdir()
    (inbox / ".processed" / "earlier.md").write_text("# earlier\n", encoding="utf-8")
    outcomes = drain_inbox(vault, inbox)
    assert outcomes == []
