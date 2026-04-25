"""Tool-specific id-suffix patterns for cleaning up imported filenames.

Each preset declares a list of regexes that match an id suffix (the
substring an export tool appends to file/folder names) and a `clean_name`
function that strips them.

Currently shipped: Notion. Add more by appending an `IdStripper` here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class IdStripper:
    """A named collection of regexes that match a tool's id suffixes."""

    name: str
    patterns: tuple[re.Pattern[str], ...]

    def strip(self, name: str) -> str:
        cleaned = name
        for pat in self.patterns:
            cleaned = pat.sub("", cleaned)
        return cleaned.strip()


# Notion appends a hex suffix to every exported file/folder, separated from
# the human name by a single space. Three shapes appear in the wild:
#   - 32-char hex:        "Page 2b272ea4086380f68217c321f16145ee.md"
#   - full UUID (8-4-4-4-12 with dashes):
#                          "Page 2b272ea4-0863-80f6-8217-c321f16145ee"
#   - short 4-4 hex:       "Untitled b9e7-65f7.md"
NOTION = IdStripper(
    name="notion",
    patterns=(
        re.compile(r" [0-9a-f]{32}"),
        re.compile(
            r" [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
        ),
        re.compile(r" [0-9a-f]{4}-[0-9a-f]{4}(?=\.[A-Za-z0-9]+$|$)"),
    ),
)


def strip_notion_ids(name: str) -> str:
    """Back-compat wrapper around the Notion preset."""

    return NOTION.strip(name)
