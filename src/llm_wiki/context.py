from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .vault import ensure_vault_exists, resolve_vault_path


@dataclass
class AppContext:
    vault_option: Path | None

    def vault_path(self) -> Path:
        return resolve_vault_path(self.vault_option)

    def existing_vault(self) -> Path:
        vault = self.vault_path()
        ensure_vault_exists(vault)
        return vault
