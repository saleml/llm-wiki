from __future__ import annotations

import json
import subprocess
from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main


def parse_output(result) -> dict:
    return json.loads(result.output)


def write_page(path: Path, page_id: str, title: str, tags: list[str], body: str, aliases: list[str] | None = None, source_paths: list[str] | None = None) -> None:
    aliases_yaml = ""
    if aliases:
        aliases_yaml = "\n".join(f'  - "{alias}"' for alias in aliases)
        aliases_yaml = f"aliases:\n{aliases_yaml}\n"
    sources_yaml = ""
    if source_paths:
        sources_yaml = "\n".join(f'  - "{entry}"' for entry in source_paths)
        sources_yaml = f"source_paths:\n{sources_yaml}\n"
    text = (
        "---\n"
        f'id: "{page_id}"\n'
        f'title: "{title}"\n'
        f"tags: {json.dumps(tags)}\n"
        f"{aliases_yaml}"
        f"{sources_yaml}"
        "---\n\n"
        f"# {title}\n\n"
        f"{body.strip()}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_vault_init_and_index_inspect(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    assert result.exit_code == 0
    payload = parse_output(result)
    assert "index.md" in payload["created"]
    assert "_sources" in payload["created"]

    write_page(
        tmp_path / "kg" / "graph-review.md",
        page_id="kg/graph-review",
        title="Graph Review",
        tags=["topic:kg", "kind:concept", "status:canonical"],
        body="""
## Summary
Graph review summary.

## Related
- [[ops/review-pass]]
""",
    )
    inspect = runner.invoke(main, ["--vault", str(tmp_path), "index", "inspect"])
    data = parse_output(inspect)
    assert data["canonical_page_count"] == 1
    assert data["categories"][0]["path"] == "kg"
    assert any(tag["tag"] == "topic:kg" for tag in data["tags"])


def test_meta_page_and_links_commands(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    page_path = tmp_path / "kg" / "graph-review.md"
    write_page(
        page_path,
        page_id="kg/graph-review",
        title="Graph Review",
        tags=["topic:kg", "kind:concept", "status:canonical"],
        aliases=["KG Review"],
        body="""
## Summary
Graph review summary with [[ops/review-pass]].

## Related
- [[ops/review-pass]]
""",
    )
    other_path = tmp_path / "ops" / "review-pass.md"
    write_page(
        other_path,
        page_id="ops/review-pass",
        title="Review Pass",
        tags=["topic:ops", "kind:procedure", "status:canonical"],
        body="""
## Summary
Review pass summary.
""",
    )

    result = runner.invoke(main, ["--vault", str(tmp_path), "meta", "add", str(page_path.relative_to(tmp_path)), "aliases", '"Graph Audit"'])
    assert result.exit_code == 0
    meta = runner.invoke(main, ["--vault", str(tmp_path), "meta", "get", str(page_path.relative_to(tmp_path)), "aliases"])
    assert "Graph Audit" in meta.output

    resolved = runner.invoke(main, ["--vault", str(tmp_path), "page", "resolve", "KG Review"])
    assert parse_output(resolved)["id"] == "kg/graph-review"

    extracted = runner.invoke(main, ["--vault", str(tmp_path), "links", "extract", str(page_path.relative_to(tmp_path))])
    assert parse_output(extracted)["links"][0]["target"] == "ops/review-pass"

    backlinks = runner.invoke(main, ["--vault", str(tmp_path), "links", "backlinks", "ops/review-pass"])
    assert parse_output(backlinks)["backlinks"][0]["count"] >= 1

    add_related = runner.invoke(
        main,
        [
            "--vault",
            str(tmp_path),
            "links",
            "add-related",
            str(other_path.relative_to(tmp_path)),
            "kg/graph-review",
            "--label",
            "Graph Review",
        ],
    )
    assert parse_output(add_related)["changed"] is True
    assert "[[kg/graph-review|Graph Review]]" in other_path.read_text(encoding="utf-8")


def test_ingest_add_for_markdown_and_tex(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])

    md_source = tmp_path / "external.md"
    md_source.write_text("# External Doc\n\nBody text.\n", encoding="utf-8")
    tex_source = tmp_path / "paper.tex"
    tex_source.write_text(r"\section{Intro} Hello \textbf{world}.", encoding="utf-8")

    result = runner.invoke(main, ["--vault", str(tmp_path), "ingest", "add", str(md_source), str(tex_source)])
    assert result.exit_code == 0
    data = parse_output(result)
    assert len(data["ingested"]) == 2
    tex_record = next(item for item in data["ingested"] if item["source_type"] == "tex")
    assert (tmp_path / tex_record["stored_path"]).exists()
    assert (tmp_path / tex_record["extracted_text_path"]).exists()


def test_validate_and_review(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])

    write_page(
        tmp_path / "kg" / "graph-review.md",
        page_id="kg/graph-review",
        title="Graph Review",
        tags=["status:canonical", "topic:kg", "kind:concept", "topic:kg"],
        source_paths=["_sources/a.md"],
        body="""
Intro paragraph that should become summary.

## Key Points
- Point
""",
    )
    write_page(
        tmp_path / "kg" / "graph-review-copy.md",
        page_id="kg/graph-review-copy",
        title="Graph Review",
        tags=["topic:kg", "kind:concept", "status:canonical"],
        body="""
## Summary
Copy summary.
""",
    )

    validate_before = runner.invoke(main, ["--vault", str(tmp_path), "validate", "run"])
    assert validate_before.exit_code == 1
    assert parse_output(validate_before)["error_count"] >= 1

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmp_path, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True, capture_output=True, text=True)

    review = runner.invoke(main, ["--vault", str(tmp_path), "review", "run", "--apply"])
    assert review.exit_code == 0
    report = parse_output(review)
    assert report["git"]["pre_review_commit"]
    assert report["git"]["post_review_commit"]
    text = (tmp_path / "kg" / "graph-review.md").read_text(encoding="utf-8")
    assert "## Summary" in text
    assert "## Related" in text
    assert "## Sources" in text
