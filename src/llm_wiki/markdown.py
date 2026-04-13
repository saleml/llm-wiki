from __future__ import annotations

import re


def ensure_title_heading(body: str, title: str) -> tuple[str, bool]:
    body = body.lstrip("\n")
    lines = body.splitlines()
    changed = False

    if lines and lines[0].startswith("# "):
        if lines[0] != f"# {title}":
            lines[0] = f"# {title}"
            changed = True
    else:
        lines.insert(0, f"# {title}")
        changed = True
        if len(lines) == 1 or lines[1].strip():
            lines.insert(1, "")

    return "\n".join(lines).rstrip() + "\n", changed


def find_section(body: str, heading: str) -> tuple[int, int, str] | None:
    pattern = re.compile(rf"(?m)^## {re.escape(heading)}\s*$")
    match = pattern.search(body)
    if not match:
        return None

    next_heading = re.search(r"(?m)^## ", body[match.end() :])
    start = match.start()
    if next_heading:
        end = match.end() + next_heading.start()
    else:
        end = len(body)
    return start, end, body[match.end() : end].strip("\n")


def ensure_section(body: str, heading: str, content: str = "") -> tuple[str, bool]:
    if find_section(body, heading):
        return body, False

    body = body.rstrip()
    section = f"\n\n## {heading}\n"
    if content:
        section += f"{content.rstrip()}\n"
    return body + section + "\n", True


def replace_section(body: str, heading: str, content: str) -> str:
    found = find_section(body, heading)
    section_text = f"## {heading}\n{content.rstrip()}\n"
    if not found:
        updated, _ = ensure_section(body, heading, content)
        return updated
    start, end, _ = found
    prefix = body[:start].rstrip()
    suffix = body[end:].lstrip("\n")
    merged = prefix + "\n\n" + section_text
    if suffix:
        merged += "\n" + suffix
    return merged.rstrip() + "\n"


def append_to_section(body: str, heading: str, line: str) -> tuple[str, bool]:
    found = find_section(body, heading)
    if not found:
        return ensure_section(body, heading, line)

    _, _, content = found
    existing_lines = [entry.strip() for entry in content.splitlines() if entry.strip()]
    if line.strip() in existing_lines:
        return body, False

    new_content = "\n".join(existing_lines + [line])
    return replace_section(body, heading, new_content), True


def has_section(body: str, heading: str) -> bool:
    return find_section(body, heading) is not None


def intro_paragraph_after_h1(body: str) -> str | None:
    lines = body.splitlines()
    if not lines:
        return None

    start = 1 if lines[0].startswith("# ") else 0
    block: list[str] = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        if not line.strip():
            if block:
                break
            continue
        block.append(line)

    if not block:
        return None
    return "\n".join(block).strip()


def remove_intro_paragraph_after_h1(body: str) -> str:
    lines = body.splitlines()
    if not lines:
        return body
    start = 1 if lines[0].startswith("# ") else 0
    prefix = lines[:start]
    index = start
    while index < len(lines) and not lines[index].strip():
        index += 1
    while index < len(lines) and lines[index].strip() and not lines[index].startswith("## "):
        index += 1
    suffix = lines[index:]
    merged = prefix + [""] + suffix
    return "\n".join(merged).strip() + "\n"
