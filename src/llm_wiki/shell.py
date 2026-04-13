from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def which(binary: str) -> str | None:
    return shutil.which(binary)


def run_command(args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        check=check,
        capture_output=True,
        text=True,
    )
