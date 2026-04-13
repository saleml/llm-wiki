from __future__ import annotations

import subprocess
from pathlib import Path

from .shell import run_command


def is_git_repo(path: Path) -> bool:
    try:
        run_command(["git", "rev-parse", "--show-toplevel"], cwd=path)
        return True
    except subprocess.CalledProcessError:
        return False


def checkpoint(path: Path, message: str, allow_empty: bool = True) -> str:
    run_command(["git", "add", "-A"], cwd=path)
    args = ["git", "commit", "-m", message]
    if allow_empty:
        args.insert(2, "--allow-empty")
    result = run_command(args, cwd=path)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return current_commit(path)


def current_commit(path: Path) -> str:
    result = run_command(["git", "rev-parse", "HEAD"], cwd=path)
    return result.stdout.strip()
