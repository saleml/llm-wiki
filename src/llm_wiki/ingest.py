from __future__ import annotations

import hashlib
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .shell import which
from .vault import append_log, unique_source_path

SUPPORTED_SUFFIXES = {
    ".md", ".txt", ".tex", ".pdf", ".html", ".htm",
    ".pptx", ".key", ".xlsx", ".docx", ".odt",
}
EXTRACTED_SUFFIXES = {".tex", ".pdf", ".html", ".htm"}
COPY_ONLY_SUFFIXES = {".pptx", ".key", ".xlsx", ".docx", ".odt"}


def find_stale_pages(vault: Path) -> dict[str, Any]:
    """Scan canonical pages' `source_hashes` frontmatter against current sources.

    Returns pages whose tracked sources have moved, been deleted, or changed
    on disk since the page was last written.
    """

    from .frontmatter import load_page
    from .vault import canonical_markdown_files

    stale: list[dict[str, Any]] = []
    unverifiable: list[dict[str, Any]] = []
    verified = 0
    for path in canonical_markdown_files(vault):
        try:
            page = load_page(path)
        except Exception:  # noqa: BLE001
            continue
        rel = str(path.relative_to(vault))
        source_hashes = page.metadata.get("source_hashes")
        source_paths = page.metadata.get("source_paths") or []
        if isinstance(source_hashes, dict) and source_hashes:
            for src_rel, stored_hash in source_hashes.items():
                full = vault / str(src_rel)
                if not full.exists():
                    stale.append(
                        {
                            "page": rel,
                            "source": str(src_rel),
                            "reason": "missing",
                            "stored_sha256": str(stored_hash),
                        }
                    )
                    continue
                current = hashlib.sha256(full.read_bytes()).hexdigest()
                if current != stored_hash:
                    stale.append(
                        {
                            "page": rel,
                            "source": str(src_rel),
                            "reason": "modified",
                            "stored_sha256": str(stored_hash),
                            "current_sha256": current,
                        }
                    )
                else:
                    verified += 1
        elif source_paths:
            unverifiable.append({"page": rel, "reason": "no source_hashes field"})
    return {
        "stale": stale,
        "unverifiable": unverifiable,
        "verified_count": verified,
    }


def ingest_paths(vault: Path, paths: list[Path]) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for path in paths:
        source = path.expanduser().resolve()
        if not source.exists():
            raise FileNotFoundError(f"Source file does not exist: {source}")
        if source.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise ValueError(f"Unsupported source type: {source.suffix}")

        source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
        stored_path = unique_source_path(vault, source)
        already_ingested = False
        if stored_path.exists():
            existing_sha = hashlib.sha256(stored_path.read_bytes()).hexdigest()
            if existing_sha == source_sha:
                already_ingested = True
            else:
                raise ValueError(
                    f"Hash-prefix collision at {stored_path.relative_to(vault)}: "
                    "existing stored source has different content than the new source. "
                    "Remove or rename the conflicting file before re-ingesting."
                )
        else:
            stored_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, stored_path)

        record = {
            "original_path": str(source),
            "stored_path": str(stored_path.relative_to(vault)),
            "sha256": source_sha,
            "source_type": source.suffix.lower().lstrip("."),
            "suggested_title": guess_title(source),
            "already_ingested": already_ingested,
        }

        suffix = source.suffix.lower()
        if suffix in EXTRACTED_SUFFIXES:
            extracted = extract_text(source)
            extracted_path = stored_path.with_suffix(".extracted.txt")
            extracted_path.write_text(extracted, encoding="utf-8")
            record["extracted_text_path"] = str(extracted_path.relative_to(vault))
            record["preview"] = excerpt(extracted)
        elif suffix in COPY_ONLY_SUFFIXES:
            size = source.stat().st_size
            record["copy_only"] = True
            record["preview"] = (
                f"[binary document: {suffix.lstrip('.').upper()}, {size} bytes] "
                f"— stored at {record['stored_path']} for reference; no text extracted."
            )
        else:
            text = source.read_text(encoding="utf-8", errors="ignore")
            record["preview"] = excerpt(text)

        log_lines = [
            f"- source: {source}",
            f"- stored: {stored_path.relative_to(vault)}",
        ]
        if already_ingested:
            log_lines.append("- already_ingested: true")
        append_log(vault, "ingest", source.name, lines=log_lines)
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


def extract_text(source: Path) -> str:
    suffix = source.suffix.lower()
    if suffix == ".tex":
        return extract_tex(source)
    if suffix == ".pdf":
        return extract_pdf(source)
    if suffix in {".html", ".htm"}:
        return extract_html(source)
    raise ValueError(f"No extractor for suffix: {suffix}")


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


def extract_pdf(source: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(source))
    pages: list[str] = []
    for page in reader.pages:
        text = page.extract_text() or ""
        if text.strip():
            pages.append(text.strip())
    return "\n\n".join(pages)


def extract_html(source: Path) -> str:
    import html2text

    converter = html2text.HTML2Text()
    converter.ignore_images = True
    converter.body_width = 0
    raw = source.read_text(encoding="utf-8", errors="ignore")
    return converter.handle(raw).strip()


def _default_inbox(vault: Path) -> Path:
    return vault / "_sources" / "inbox"


def _archive_processed(inbox: Path, source_file: Path, subdir: str) -> Path:
    target_dir = inbox / subdir
    target_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    target = target_dir / f"{stamp}-{source_file.name}"
    # collision-safe: append counter
    counter = 1
    while target.exists():
        target = target_dir / f"{stamp}-{counter}-{source_file.name}"
        counter += 1
    source_file.rename(target)
    return target


def _is_inbox_candidate(path: Path, inbox: Path) -> bool:
    if not path.is_file():
        return False
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        return False
    try:
        rel = path.relative_to(inbox)
    except ValueError:
        return False
    # skip anything under a reserved sub-folder like .processed / .failed
    if any(part.startswith(".") for part in rel.parts):
        return False
    return True


def process_inbox_file(vault: Path, inbox: Path, path: Path) -> dict[str, Any]:
    """Ingest a single inbox file and archive it on success/failure.

    Returns an outcome dict suitable for streaming to JSONL output.
    """

    try:
        result = ingest_paths(vault, [path])
    except Exception as exc:  # noqa: BLE001
        archived = _archive_processed(inbox, path, ".failed")
        return {
            "source": str(path),
            "error": str(exc),
            "archived_to": str(archived),
            "status": "failed",
        }
    archived = _archive_processed(inbox, path, ".processed")
    return {
        "source": str(path),
        "archived_to": str(archived),
        "ingested": result["ingested"],
        "status": "ok",
    }


def drain_inbox(
    vault: Path,
    inbox: Path | None = None,
    *,
    on_outcome: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Ingest every supported file currently sitting in the inbox."""

    inbox = inbox or _default_inbox(vault)
    inbox.mkdir(parents=True, exist_ok=True)
    outcomes: list[dict[str, Any]] = []
    for entry in sorted(inbox.iterdir()):
        if not _is_inbox_candidate(entry, inbox):
            continue
        outcome = process_inbox_file(vault, inbox, entry)
        outcomes.append(outcome)
        if on_outcome is not None:
            on_outcome(outcome)
    return outcomes


def watch_inbox(
    vault: Path,
    inbox: Path | None = None,
    *,
    once: bool = False,
    on_outcome: Callable[[dict[str, Any]], None] | None = None,
    settle_seconds: float = 0.2,
) -> None:
    """Drain the inbox, then block on a watchdog observer until interrupted.

    If `once` is True, return after the initial drain.
    """

    inbox = inbox or _default_inbox(vault)
    drain_inbox(vault, inbox, on_outcome=on_outcome)
    if once:
        return

    # Local import so tests that stub out the daemon loop don't need watchdog.
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    class _Handler(FileSystemEventHandler):
        def on_created(self, event: Any) -> None:  # noqa: D401
            if event.is_directory:
                return
            path = Path(event.src_path)
            # wait for the file to stop growing (large PDF still copying)
            if settle_seconds > 0:
                last_size = -1
                for _ in range(50):
                    try:
                        size = path.stat().st_size
                    except FileNotFoundError:
                        return
                    if size == last_size:
                        break
                    last_size = size
                    time.sleep(settle_seconds)
            if not _is_inbox_candidate(path, inbox):
                return
            outcome = process_inbox_file(vault, inbox, path)
            if on_outcome is not None:
                on_outcome(outcome)

    observer = Observer()
    observer.schedule(_Handler(), str(inbox), recursive=False)
    observer.start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
