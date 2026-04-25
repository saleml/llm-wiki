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


def _write_page_with_source_hashes(
    path: Path,
    *,
    page_id: str,
    source_path: str,
    source_sha: str,
) -> None:
    text = (
        "---\n"
        f'id: "{page_id}"\n'
        f'title: "{page_id}"\n'
        f'tags: ["topic/test"]\n'
        f'source_paths:\n  - "{source_path}"\n'
        f'source_hashes:\n  "{source_path}": "{source_sha}"\n'
        "---\n\n"
        f"# {page_id}\n\nBody.\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_ingest_stale_detects_modified_and_missing(tmp_path: Path) -> None:
    import hashlib

    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    src = tmp_path / "paper.md"
    src.write_text("original", encoding="utf-8")
    ingest_result = runner.invoke(
        main, ["--vault", str(tmp_path), "ingest", "add", str(src)]
    )
    stored_rel = json.loads(ingest_result.output)["ingested"][0]["stored_path"]
    sha = json.loads(ingest_result.output)["ingested"][0]["sha256"]

    _write_page_with_source_hashes(
        tmp_path / "page.md",
        page_id="page",
        source_path=stored_rel,
        source_sha=sha,
    )

    # fresh: nothing stale
    result = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "stale"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["stale"] == []
    assert payload["verified_count"] == 1

    # modify the stored source in place → stale
    (tmp_path / stored_rel).write_text("modified content", encoding="utf-8")
    result = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "stale"])
    payload = json.loads(result.output)
    assert len(payload["stale"]) == 1
    assert payload["stale"][0]["reason"] == "modified"

    # delete the stored source → missing
    (tmp_path / stored_rel).unlink()
    result = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "stale"])
    payload = json.loads(result.output)
    assert len(payload["stale"]) == 1
    assert payload["stale"][0]["reason"] == "missing"


def test_ingest_office_doc_copy_only(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    pptx = tmp_path / "slides.pptx"
    # A realistic PPTX is a zip; for this test any non-empty bytes suffice.
    pptx.write_bytes(b"PK\x03\x04" + b"\x00" * 50)
    result = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "add", str(pptx)])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    record = payload["ingested"][0]
    assert record["source_type"] == "pptx"
    assert record["copy_only"] is True
    assert "PPTX" in record["preview"]
    # File was stored under _sources, no .extracted.txt sibling.
    assert (tmp_path / record["stored_path"]).exists()
    assert "extracted_text_path" not in record


def test_ingest_stale_reports_unverifiable_without_hashes(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    # page with source_paths but no source_hashes
    (tmp_path / "page.md").write_text(
        "---\n"
        'id: "page"\n'
        'title: "page"\n'
        'tags: ["topic/test"]\n'
        'source_paths:\n  - "_sources/something.pdf"\n'
        "---\n\n# page\n",
        encoding="utf-8",
    )
    result = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "stale"])
    payload = json.loads(result.output)
    assert payload["stale"] == []
    assert len(payload["unverifiable"]) == 1
