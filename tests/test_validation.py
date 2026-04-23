from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from click.testing import CliRunner

from llm_wiki.cli import main


def _init(tmp_path: Path) -> None:
    CliRunner().invoke(main, ["--vault", str(tmp_path), "vault", "init"])


def _write(path: Path, *, coverage: str, updated_at: str) -> None:
    path.write_text(
        "---\n"
        'id: "p"\n'
        'title: "P"\n'
        'tags: ["topic/test"]\n'
        f'coverage: "{coverage}"\n'
        f'updated_at: "{updated_at}"\n'
        "---\n\n"
        "# P\n\n## Summary\nBody.\n\n## Related\n",
        encoding="utf-8",
    )


def test_validate_accepts_known_coverage_values(tmp_path: Path) -> None:
    _init(tmp_path)
    _write(
        tmp_path / "p.md",
        coverage="high",
        updated_at=datetime.now().strftime("%Y-%m-%d"),
    )
    result = CliRunner().invoke(main, ["--vault", str(tmp_path), "validate", "run"])
    payload = json.loads(result.output)
    types = {f["type"] for f in payload["findings"]}
    assert "invalid_coverage" not in types
    assert "low_coverage_stale" not in types


def test_validate_rejects_unknown_coverage(tmp_path: Path) -> None:
    _init(tmp_path)
    _write(
        tmp_path / "p.md",
        coverage="whatever",
        updated_at=datetime.now().strftime("%Y-%m-%d"),
    )
    result = CliRunner().invoke(main, ["--vault", str(tmp_path), "validate", "run"])
    payload = json.loads(result.output)
    types = {f["type"] for f in payload["findings"]}
    assert "invalid_coverage" in types


def test_validate_flags_low_coverage_that_is_stale(tmp_path: Path) -> None:
    _init(tmp_path)
    stale_date = (datetime.now() - timedelta(days=120)).strftime("%Y-%m-%d")
    _write(tmp_path / "p.md", coverage="low", updated_at=stale_date)
    result = CliRunner().invoke(
        main, ["--vault", str(tmp_path), "validate", "run", "--stale-days", "30"]
    )
    payload = json.loads(result.output)
    stale = [f for f in payload["findings"] if f["type"] == "low_coverage_stale"]
    assert len(stale) == 1
    assert stale[0]["days_old"] >= 120


def test_validate_low_coverage_but_fresh_is_fine(tmp_path: Path) -> None:
    _init(tmp_path)
    _write(
        tmp_path / "p.md",
        coverage="low",
        updated_at=datetime.now().strftime("%Y-%m-%d"),
    )
    result = CliRunner().invoke(
        main, ["--vault", str(tmp_path), "validate", "run", "--stale-days", "30"]
    )
    payload = json.loads(result.output)
    types = {f["type"] for f in payload["findings"]}
    assert "low_coverage_stale" not in types
