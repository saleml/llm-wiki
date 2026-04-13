from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .shell import which
from .vault import append_log, unique_source_path

SUPPORTED_SUFFIXES = {".md", ".txt", ".tex"}


def ingest_paths(vault: Path, paths: list[Path]) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for path in paths:
        source = path.expanduser().resolve()
        if not source.exists():
            raise FileNotFoundError(f"Source file does not exist: {source}")
        if source.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise ValueError(f"Unsupported source type: {source.suffix}")

        stored_path = unique_source_path(vault, source)
        stored_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, stored_path)

        record = {
            "original_path": str(source),
            "stored_path": str(stored_path.relative_to(vault)),
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "source_type": source.suffix.lower().lstrip("."),
            "suggested_title": guess_title(source),
        }

        if source.suffix.lower() == ".tex":
            extracted = extract_tex(source)
            extracted_path = stored_path.with_suffix(".extracted.txt")
            extracted_path.write_text(extracted, encoding="utf-8")
            record["extracted_text_path"] = str(extracted_path.relative_to(vault))
            record["preview"] = excerpt(extracted)
        else:
            text = source.read_text(encoding="utf-8", errors="ignore")
            record["preview"] = excerpt(text)

        append_log(
            vault,
            "ingest",
            source.name,
            lines=[
                f"- source: {source}",
                f"- stored: {stored_path.relative_to(vault)}",
            ],
        )
        record["index_refresh_recommended"] = True
        records.append(record)
    return {"ingested": records}


def guess_title(source: Path) -> str:
    if source.suffix.lower() == ".md":
        for line in source.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("# "):
                return line[2:].strip()
            if line.strip():
                return line.strip()[:120]
    return source.stem.replace("-", " ").replace("_", " ").strip().title()


def excerpt(text: str, length: int = 280) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= length:
        return collapsed
    return collapsed[: length - 3] + "..."


def extract_tex(source: Path) -> str:
    if which("detex"):
        result = subprocess.run(["detex", str(source)], capture_output=True, text=True, check=True)
        return result.stdout.strip()
    raw = source.read_text(encoding="utf-8", errors="ignore")
    return fallback_detex(raw)


def fallback_detex(raw: str) -> str:
    stripped = raw
    for pattern in (r"\\begin\{.*?\}", r"\\end\{.*?\}", r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?(?:\{[^}]*\})?"):
        stripped = __import__("re").sub(pattern, " ", stripped)
    return " ".join(stripped.split())
