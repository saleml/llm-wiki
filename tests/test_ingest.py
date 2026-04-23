from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main
from llm_wiki.ingest import unique_source_path


def test_ingest_same_source_twice_is_dedup(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])

    src = tmp_path / "paper.md"
    src.write_text("# Paper\n\nBody.\n", encoding="utf-8")

    first = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "add", str(src)])
    second = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "add", str(src)])
    assert first.exit_code == 0
    assert second.exit_code == 0
    first_payload = json.loads(first.output)
    second_payload = json.loads(second.output)
    assert first_payload["ingested"][0]["already_ingested"] is False
    assert second_payload["ingested"][0]["already_ingested"] is True
    assert first_payload["ingested"][0]["sha256"] == second_payload["ingested"][0]["sha256"]


def test_ingest_hash_prefix_collision_is_rejected(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])

    src = tmp_path / "paper.md"
    src.write_text("# Paper\n\nOriginal body.\n", encoding="utf-8")

    expected_stored = unique_source_path(tmp_path, src)
    expected_stored.parent.mkdir(parents=True, exist_ok=True)
    expected_stored.write_text("# Paper\n\nSomething entirely different.\n", encoding="utf-8")

    result = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "add", str(src)])
    assert result.exit_code != 0
    assert "collision" in result.output.lower()
