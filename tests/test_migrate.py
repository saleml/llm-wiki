from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main
from llm_wiki.frontmatter import load_page


def parse_output(result) -> dict:
    return json.loads(result.output)


NOTION_PAGE = """---
description: "Epistemic uncertainty in GFlowNets via Bayesian posterior over generative policies"
tags:
  - type/research-idea
  - topic/gflownets
  - topic/bayesian
  - status/active
notion_path: "Private & Shared / Research ideas / Bayesian GFlowNets.md"
imported: 2026-03-09
---

# Bayesian GFlowNets

current gfns don't take into account the size of the terminating space.

### Core Question

How can we formulate a GFN that knows what it doesn't know?
"""


NOTION_PAGE_WITH_PERIOD_DESC = """---
description: "Intro notes. Covers variational inference and posterior approximation."
tags:
  - type/concept
  - topic/bayesian
---

Body without an H1, without a Summary section.
"""


NOTION_PAGE_NO_DESC_NO_H1 = """---
tags:
  - topic/misc
---

Body content only.
"""


RAW_SUBPAGE = """# Research Proposal Template

Some body content, no frontmatter.
"""


def setup_vault(tmp_path: Path) -> Path:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    (tmp_path / "bayesian-gflownets.md").write_text(NOTION_PAGE, encoding="utf-8")
    (tmp_path / "bayesian-intro.md").write_text(NOTION_PAGE_WITH_PERIOD_DESC, encoding="utf-8")
    (tmp_path / "misc.md").write_text(NOTION_PAGE_NO_DESC_NO_H1, encoding="utf-8")
    (tmp_path / "assets").mkdir(exist_ok=True)
    (tmp_path / "assets" / "raw-subpage.md").write_text(RAW_SUBPAGE, encoding="utf-8")
    return tmp_path


def test_migrate_notion_dry_run_reports_actions(tmp_path: Path) -> None:
    setup_vault(tmp_path)
    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(tmp_path), "migrate", "notion"])
    assert result.exit_code == 0
    payload = parse_output(result)

    assert payload["dry_run"] is True
    assert payload["migrated_count"] == 3
    # assets/ is now reserved (treated like _sources/ and _notes/), so
    # files dropped there are no longer canonical and not counted.
    assert payload["skipped_no_frontmatter_count"] == 0

    by_path = {entry["path"]: entry["actions"] for entry in payload["migrated"]}
    assert set(by_path["bayesian-gflownets.md"]) == {"add_id", "add_title", "populate_summary"}
    assert set(by_path["bayesian-intro.md"]) == {"add_id", "add_title", "populate_summary"}
    assert "populate_summary" not in by_path["misc.md"]

    # dry-run must not touch files
    untouched = (tmp_path / "bayesian-gflownets.md").read_text(encoding="utf-8")
    assert "id:" not in untouched.split("---")[1]


def test_migrate_notion_apply_transforms_pages(tmp_path: Path) -> None:
    setup_vault(tmp_path)
    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(tmp_path), "migrate", "notion", "--apply"])
    assert result.exit_code == 0
    payload = parse_output(result)
    assert payload["dry_run"] is False
    assert payload["migrated_count"] == 3

    # H1 preserved as title for the first page
    page_a = load_page(tmp_path / "bayesian-gflownets.md")
    assert page_a.metadata["id"] == "bayesian-gflownets"
    assert page_a.metadata["title"] == "Bayesian GFlowNets"
    # Tags are left in their original Obsidian-native `prefix/value` form.
    assert sorted(page_a.metadata["tags"]) == sorted(
        ["type/research-idea", "topic/gflownets", "topic/bayesian", "status/active"]
    )
    assert "## Summary" in page_a.body
    assert "Epistemic uncertainty in GFlowNets" in page_a.body

    # No H1 → first sentence of description (ends at the period)
    page_b = load_page(tmp_path / "bayesian-intro.md")
    assert page_b.metadata["title"] == "Intro notes."

    # No H1, no description → filename fallback
    page_c = load_page(tmp_path / "misc.md")
    assert page_c.metadata["title"] == "Misc"
    # No summary populated because no description
    assert "## Summary" not in page_c.body

    # Assets subpage left alone
    untouched = (tmp_path / "assets" / "raw-subpage.md").read_text(encoding="utf-8")
    assert untouched == RAW_SUBPAGE

    # Log appended
    log = (tmp_path / "log.md").read_text(encoding="utf-8")
    assert "migrate" in log


def test_migrate_notion_is_idempotent(tmp_path: Path) -> None:
    setup_vault(tmp_path)
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "migrate", "notion", "--apply"])
    second = runner.invoke(main, ["--vault", str(tmp_path), "migrate", "notion", "--apply"])
    payload = parse_output(second)
    assert payload["migrated_count"] == 0
    assert payload["already_clean_count"] == 3


def test_migrate_notion_prefix_by_folder_avoids_id_collision(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    for folder in ("kg", "ops"):
        p = tmp_path / folder / "a.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            "---\n"
            'description: "A page"\n'
            "tags:\n  - topic/shared\n"
            "---\n\n"
            "# A\n\nBody.\n",
            encoding="utf-8",
        )

    # Without --prefix-by-folder: ids collide (both 'a')
    baseline = runner.invoke(
        main,
        ["--vault", str(tmp_path), "migrate", "notion"],
    )
    actions_by_path = {
        entry["path"]: entry["actions"]
        for entry in parse_output(baseline)["migrated"]
    }
    # sanity: both files planned add_id
    assert "add_id" in actions_by_path["kg/a.md"]
    assert "add_id" in actions_by_path["ops/a.md"]

    # With --prefix-by-folder applied: ids are unique
    runner.invoke(
        main,
        ["--vault", str(tmp_path), "migrate", "notion", "--apply", "--prefix-by-folder"],
    )
    page_kg = load_page(tmp_path / "kg" / "a.md")
    page_ops = load_page(tmp_path / "ops" / "a.md")
    assert page_kg.metadata["id"] == "kg/a"
    assert page_ops.metadata["id"] == "ops/a"


def test_migrate_notion_dedupe_flag_merges_and_disambiguates(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    # Two near-identical pages that will collapse to one canonical + alias.
    same_body = "Parametric transformations for sampling. Body content shared between near-duplicates."
    (tmp_path / "paper.md").write_text(
        "---\n"
        'description: "Near dup A"\n'
        'tags:\n  - topic/test\n'
        "---\n\n"
        f"# Paper\n\n{same_body}\n",
        encoding="utf-8",
    )
    (tmp_path / "paper-1.md").write_text(
        "---\n"
        'description: "Near dup B"\n'
        'tags:\n  - topic/test\n'
        "---\n\n"
        f"# Paper\n\n{same_body}\n",
        encoding="utf-8",
    )
    # Two distinct pages whose bodies are different but titles identical
    # → title disambiguation (no merge).
    (tmp_path / "alpha.md").write_text(
        "---\n"
        'description: "Concept A"\n'
        'tags:\n  - topic/test\n'
        "---\n\n"
        "# Concept\n\nAn entirely different explanation.\n",
        encoding="utf-8",
    )
    (tmp_path / "beta.md").write_text(
        "---\n"
        'description: "Concept B"\n'
        'tags:\n  - topic/test\n'
        "---\n\n"
        "# Concept\n\nYet another, unrelated body.\n",
        encoding="utf-8",
    )

    result = runner.invoke(
        main,
        [
            "--vault",
            str(tmp_path),
            "migrate",
            "notion",
            "--apply",
            "--dedupe",
        ],
    )
    assert result.exit_code == 0
    payload = parse_output(result)
    dedupe = payload["dedupe_report"]
    assert len(dedupe["deleted"]) == 1
    assert dedupe["deleted"][0]["path"] == "paper-1.md"
    assert any(
        entry["new_title"].endswith("(alpha)") or entry["new_title"].endswith("(beta)")
        for entry in dedupe["disambiguated"]
    )
    assert not (tmp_path / "paper-1.md").exists()

    validate = runner.invoke(main, ["--vault", str(tmp_path), "validate", "run"])
    assert validate.exit_code == 0


def test_migrate_notion_include_orphans_inherits_parent_tags(tmp_path: Path) -> None:
    setup_vault(tmp_path)
    # The fixture seeded a subpage in assets/, but assets/ is now reserved.
    # Move the orphan into a regular subfolder so the migrate walker finds it.
    (tmp_path / "assets" / "raw-subpage.md").unlink()
    orphan_dir = tmp_path / "subpages"
    orphan_dir.mkdir(exist_ok=True)
    orphan_path = orphan_dir / "bayesian-gflownets__Follow_up_note_abc123.md"
    orphan_path.write_text(
        "# Follow-up note\n\nMore details about the parent concept.\n",
        encoding="utf-8",
    )
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "migrate", "notion", "--apply"])
    result = runner.invoke(
        main,
        ["--vault", str(tmp_path), "migrate", "notion", "--apply", "--include-orphans"],
    )
    assert result.exit_code == 0
    payload = parse_output(result)
    assert payload["include_orphans"] is True
    assert payload["migrated_count"] == 1  # only the orphan

    page = load_page(orphan_path)
    assert page.metadata["id"] == "bayesian-gflownets-follow-up-note-abc123"
    assert page.metadata["title"] == "Follow-up note"
    tags = page.metadata["tags"]
    # inherited from parent + the subpage marker
    assert "topic/gflownets" in tags
    assert "topic/bayesian" in tags
    assert "type/notion-subpage" in tags


def test_pdf_and_html_ingest(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])

    pdf_path = tmp_path / "sample.pdf"
    _make_minimal_pdf(pdf_path, "Hello PDF World")

    html_path = tmp_path / "sample.html"
    html_path.write_text(
        "<html><body><h1>Heading</h1><p>Hello <b>HTML</b> World</p></body></html>",
        encoding="utf-8",
    )

    result = runner.invoke(
        main,
        ["--vault", str(tmp_path), "ingest", "add", str(pdf_path), str(html_path)],
    )
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert len(payload["ingested"]) == 2

    pdf_record = next(item for item in payload["ingested"] if item["source_type"] == "pdf")
    html_record = next(item for item in payload["ingested"] if item["source_type"] == "html")

    pdf_extracted = (tmp_path / pdf_record["extracted_text_path"]).read_text(encoding="utf-8")
    assert "Hello PDF World" in pdf_extracted

    html_extracted = (tmp_path / html_record["extracted_text_path"]).read_text(encoding="utf-8")
    assert "Heading" in html_extracted
    assert "Hello" in html_extracted and "World" in html_extracted


def test_wikilinks_inside_fenced_code_are_ignored(tmp_path: Path) -> None:
    from llm_wiki.links import extract_wikilinks

    body = (
        "Outside [[real-page]] reference.\n"
        "\n"
        "```sh\n"
        'if [[ ! -d "$DIR" ]]; then echo nope; fi\n'
        "```\n"
        "\n"
        "```toml\n"
        "[[tool.uv.index]]\n"
        "```\n"
        "\n"
        "Still outside [[another-real-page]] here.\n"
    )
    targets = [link.target for link in extract_wikilinks(body)]
    assert targets == ["real-page", "another-real-page"]


def test_wikilinks_inside_inline_code_are_ignored(tmp_path: Path) -> None:
    from llm_wiki.links import extract_wikilinks

    body = "See `[[not-a-wikilink]]` for context, but [[real-link]] is real.\n"
    targets = [link.target for link in extract_wikilinks(body)]
    assert targets == ["real-link"]


def _make_minimal_pdf(path: Path, text: str) -> None:
    from pypdf import PdfWriter
    from pypdf.generic import RectangleObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    # Some pypdf versions lack a direct text API; build a minimal content stream.
    from pypdf.generic import ContentStream, NameObject, create_string_object
    from pypdf.generic import DecodedStreamObject

    stream = DecodedStreamObject()
    escaped = text.replace("(", r"\(").replace(")", r"\)")
    stream.set_data(
        f"BT /F1 18 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    )
    page[NameObject("/Contents")] = stream
    # Ensure a Font resource exists referenced by /F1
    from pypdf.generic import DictionaryObject

    font = DictionaryObject()
    font[NameObject("/Type")] = NameObject("/Font")
    font[NameObject("/Subtype")] = NameObject("/Type1")
    font[NameObject("/BaseFont")] = NameObject("/Helvetica")
    resources = DictionaryObject()
    fonts = DictionaryObject()
    fonts[NameObject("/F1")] = font
    resources[NameObject("/Font")] = fonts
    page[NameObject("/Resources")] = resources

    with path.open("wb") as fh:
        writer.write(fh)
