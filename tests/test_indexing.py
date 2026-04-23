from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main


def _init(tmp_path: Path) -> None:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])


def _page(path: Path, *, pid: str, title: str, targets: list[str]) -> None:
    related_lines = "\n".join(f"- [[{target}]]" for target in targets)
    path.write_text(
        "---\n"
        f'id: "{pid}"\n'
        f'title: "{title}"\n'
        'tags: ["topic/test"]\n'
        "---\n\n"
        f"# {title}\n\n## Summary\nS.\n\n## Related\n{related_lines}\n",
        encoding="utf-8",
    )


def _vault(tmp_path: Path) -> Path:
    _init(tmp_path)
    _page(tmp_path / "a.md", pid="a", title="A", targets=["b"])
    _page(tmp_path / "b.md", pid="b", title="B", targets=[])
    return tmp_path


def test_graph_export_json(tmp_path: Path) -> None:
    _vault(tmp_path)
    result = CliRunner().invoke(
        main, ["--vault", str(tmp_path), "index", "graph", "export", "--format", "json"]
    )
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert {"id": "a", "title": "A"} in data["nodes"]
    assert {"id": "b", "title": "B"} in data["nodes"]
    assert {"from": "a", "to": "b"} in data["edges"]


def test_graph_export_mermaid(tmp_path: Path) -> None:
    _vault(tmp_path)
    result = CliRunner().invoke(
        main,
        ["--vault", str(tmp_path), "index", "graph", "export", "--format", "mermaid"],
    )
    assert result.exit_code == 0
    assert result.output.startswith("graph LR")
    assert "a --> b" in result.output
    assert '["A"]' in result.output


def test_graph_export_dot(tmp_path: Path) -> None:
    _vault(tmp_path)
    result = CliRunner().invoke(
        main, ["--vault", str(tmp_path), "index", "graph", "export", "--format", "dot"]
    )
    assert result.exit_code == 0
    assert result.output.startswith("digraph LLMWiki")
    assert '"a" -> "b";' in result.output


def test_graph_export_out_writes_file(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    out = tmp_path / "out.mmd"
    result = CliRunner().invoke(
        main,
        [
            "--vault",
            str(vault),
            "index",
            "graph",
            "export",
            "--format",
            "mermaid",
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0
    assert out.exists()
    assert out.read_text(encoding="utf-8").startswith("graph LR")
    payload = json.loads(result.output)
    assert payload["format"] == "mermaid"
    assert payload["bytes"] > 0
