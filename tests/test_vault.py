from __future__ import annotations

import json
from pathlib import Path

import yaml
from click.testing import CliRunner

from llm_wiki.cli import main
from llm_wiki.vault import SCHEMA_VERSION


def test_vault_init_writes_schema_file(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["schema_version"] == SCHEMA_VERSION
    assert any(entry.endswith("schema.yaml") for entry in payload["created"])

    schema_path = tmp_path / ".llm-wiki" / "schema.yaml"
    assert schema_path.exists()
    schema = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    assert schema["version"] == SCHEMA_VERSION
    assert schema["created_by"] == "llm-wiki"


def test_vault_init_preserves_existing_schema(tmp_path: Path) -> None:
    runner = CliRunner()
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    schema_path = tmp_path / ".llm-wiki" / "schema.yaml"
    original = schema_path.read_text(encoding="utf-8")

    # Re-running init must not rewrite the schema (especially not created_at).
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    assert schema_path.read_text(encoding="utf-8") == original


def test_vault_info_reports_schema_status(tmp_path: Path) -> None:
    runner = CliRunner()
    # Uninitialized vault
    tmp_path.mkdir(exist_ok=True)
    info = runner.invoke(main, ["--vault", str(tmp_path), "vault", "info"])
    assert info.exit_code == 0
    payload = json.loads(info.output)
    assert payload["initialized"] is False
    assert payload["schema_version"] is None
    assert payload["current_schema_version"] == SCHEMA_VERSION

    # After init
    runner.invoke(main, ["--vault", str(tmp_path), "vault", "init"])
    info2 = runner.invoke(main, ["--vault", str(tmp_path), "vault", "info"])
    payload2 = json.loads(info2.output)
    assert payload2["initialized"] is True
    assert payload2["schema_version"] == SCHEMA_VERSION
