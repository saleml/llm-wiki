"""Generic asset (image/PDF/office-doc) handling for any markdown import."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from urllib.parse import unquote

from .ids import strip_notion_ids
from .paths import unique_path


_MEDIA_SUFFIXES = {
    # Images and video.
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".heic", ".avif",
    ".mp4", ".mov", ".webm", ".m4v",
    # Documents.
    ".pdf",
    ".pptx", ".ppt", ".key",
    ".xlsx", ".xls", ".numbers", ".ods",
    ".docx", ".doc", ".odt", ".rtf", ".pages",
    # Audio.
    ".mp3", ".wav", ".m4a", ".ogg",
    # Archives.
    ".zip",
}
_LINK_RE = re.compile(
    r"(!?)\[([^\]]*)\]\((?!https?://|//|mailto:|#)([^)]+)\)"
)
_SAFE_BASENAME_RE = re.compile(r"[^\w.\-]")


def _safe_asset_name(name: str) -> str:
    return _SAFE_BASENAME_RE.sub("_", name)


def inline_assets_into_vault(
    content: str,
    source_dir: Path,
    assets_dir: Path,
    file_stem: str,
    *,
    id_map: dict[Path, str] | None = None,
    csv_id_map: dict[Path, str] | None = None,
    source_root: Path | None = None,
) -> tuple[str, list[Path]]:
    """Rewrite relative links in `content` for migration into a vault.

    See migrate_raw / older notion.py for the exhaustive contract; the
    behavior is unchanged.
    """

    id_map = id_map or {}
    csv_id_map = csv_id_map or {}
    copied: list[Path] = []
    source_dir_resolved = source_dir.resolve()
    boundary = (source_root or source_dir).resolve()

    def _replace(match: re.Match[str]) -> str:
        bang = match.group(1)
        label = match.group(2)
        raw_url = unquote(match.group(3))
        url_path, _, fragment = raw_url.partition("#")
        if not url_path:
            return match.group(0)
        candidate = (source_dir / url_path).resolve()
        try:
            candidate.relative_to(boundary)
        except ValueError:
            return match.group(0)

        canonical_id = id_map.get(candidate) or csv_id_map.get(candidate)
        if canonical_id and not bang:
            fragment_part = f"#{fragment}" if fragment else ""
            label_text = label.strip() or canonical_id
            if label_text == canonical_id:
                return f"[[{canonical_id}{fragment_part}]]"
            return f"[[{canonical_id}{fragment_part}|{label_text}]]"

        if not candidate.is_file():
            return match.group(0)
        # `.md` and `.csv` are wiki-content, not assets. If they're not in
        # the id_map (orphan / skipped / errored) we leave the link as a
        # visible broken markdown link rather than silently copying the
        # source file into `assets/` and producing a non-canonical
        # missing-metadata page.
        if candidate.suffix.lower() in (".md", ".csv"):
            return match.group(0)
        new_name = f"{file_stem}__{_safe_asset_name(candidate.name)}"
        dst = assets_dir / new_name
        if not dst.exists():
            assets_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, dst)
        copied.append(dst)
        return f"{bang}[{label}](assets/{new_name})"

    new_content = _LINK_RE.sub(_replace, content)
    return new_content, copied


def collect_unreferenced_assets(
    source_root: Path,
    assets_dir: Path,
    *,
    exts: set[str] | None = None,
) -> list[dict[str, str]]:
    """Copy every media file under ``source_root`` into ``assets_dir``."""

    asset_exts = exts or _MEDIA_SUFFIXES
    records: list[dict[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(source_root):
        dirnames.sort()
        for filename in sorted(filenames):
            ext = Path(filename).suffix.lower()
            if ext not in asset_exts:
                continue
            src = Path(dirpath) / filename
            safe = _safe_asset_name(strip_notion_ids(filename))
            dst = unique_path(assets_dir / safe)
            assets_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            records.append(
                {
                    "source": str(src.relative_to(source_root)),
                    "dest": str(dst.relative_to(assets_dir.parent))
                    if dst.is_relative_to(assets_dir.parent)
                    else str(dst),
                }
            )
    return records
