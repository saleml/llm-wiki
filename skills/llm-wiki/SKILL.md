---
name: "llm-wiki"
description: "Use for pluggable project knowledge-base workflows: consult a separate LLM wiki vault during normal work, ingest `.md`/`.txt`/`.tex` sources, inspect or update page metadata, resolve IDs and backlinks, capture approved lessons from the current thread, and run deep wiki/KG review and restructuring."
---

# LLM Wiki

Use this skill when prior project knowledge, source summaries, conventions, lessons learned, or existing concept pages may help with the task. This skill can be invoked directly by the user or consulted as a supplementary step during unrelated work.

The live vault is separate from this harness repo. Resolve it from `LLM_WIKI_ROOT`. If `LLM_WIKI_ROOT` is not set, the CLI falls back to the current working directory.

## Primary Contract

- The skill is the main workflow surface.
- Search and obvious filesystem operations stay shell-first.
- The `llm-wiki` CLI is reserved for complex or fragile operations:
  - vault initialization
  - ingest plumbing
  - frontmatter reads and writes
  - page ID or alias resolution
  - wikilink extraction and backlinks
  - `Related` section insertion
  - index inspection
  - validation
  - deep review orchestration

Prefer `uv run llm-wiki ...` when working inside this harness repo. If the package is installed globally, `llm-wiki ...` is fine.

## Vault Contract

Reserved files:

- `index.md`
- `log.md`

Reserved directories:

- `_sources/`
- `_notes/`

All other top-level directories are semantic categories managed by Codex. These categories may change over time to improve retrieval and graph structure.

The vault should be a git repo before running `llm-wiki review run --apply`.

## Page Contract

Canonical pages require flat YAML frontmatter with at least:

```yaml
---
id: "kg/graph-review"
title: "Graph Review"
tags: ["topic/kg", "kind/concept", "status/canonical"]
---
```

Typed tags may use either `prefix/value` (Obsidian-native; renders as nested tags in Obsidian's tag pane) or `prefix:value` — both are accepted by the validator. Prefer `prefix/value` when the vault is viewed in Obsidian, since colons make tags unclickable there.

Recommended additional fields:

```yaml
aliases: ["KG Review"]
updated_at: "2026-04-10"
source_paths:
  - "_sources/example.md"
```

Canonical pages must include a fixed scaffold:

```md
# Concept Title

## Summary
...

## Key Points
...

## Related
...

## Sources
...
```

Free-form sections are allowed before, between, or after the standard sections.

Use stable-ID wikilinks as the canonical internal format:

- `[[kg/graph-review]]`
- `[[kg/graph-review|deep review]]`
- `[[kg/graph-review#Summary]]`

Do not prefer path-based Markdown links for internal vault references.

## Simple Operations Stay Shell-First

Use these directly instead of inventing CLI wrappers:

- search: `find`, `rg`
- move or rename: `mv`
- copy: `cp`
- create folders: `mkdir -p`
- inspect files: `sed`, `awk`, `head`, `tail`
- direct git operations when review checkpointing is not needed

Useful shell patterns are in:

- `references/search-patterns.md`
- `references/maintenance.md`

## Quick Consult

When a normal task might benefit from prior knowledge:

1. Search the semantic tree with `find` and `rg`.
2. Use `llm-wiki page resolve <id-or-alias>` if you need a stable page lookup.
3. Use `llm-wiki links backlinks <page-id>` when backlinks will help discover related context.
4. Read only the relevant pages, not the entire vault.
5. Cite the pages you used in your reasoning.

## Ingest

Supported source types:

- `.md`
- `.txt`
- `.tex`

Workflow:

1. Run `uv run llm-wiki ingest add <path...>`.
2. Read the JSON result for copied source paths, extracted `.tex` text, and previews.
3. Search the vault for existing related concepts with `find` and `rg`.
4. Update an existing canonical page when it already covers the concept; otherwise create a new page in the best semantic folder.
5. Proactively build KG edges:
   - insert inline wikilinks in the body where concepts are referenced
   - update `## Related` on touched pages
   - add reverse or sibling links where they improve navigation
6. Update frontmatter fields with `llm-wiki meta set` or `llm-wiki meta add` when needed.
7. Refresh `index.md` manually using `llm-wiki index inspect` as the fact source.

## Maintain `index.md`

`index.md` is curated by the agent, not mechanically generated.

Use `uv run llm-wiki index inspect` to gather:

- current semantic tree
- canonical page counts
- discovered typed tags
- likely hub pages
- missing required metadata or sections

Use those facts to rewrite `index.md` as human-readable navigation:

- high-level structure
- dynamic category list
- global tag registry
- key concept hubs
- short guidance on how to traverse the vault

## Deep Review

Run:

```bash
uv run llm-wiki review run --apply
```

This command:

- validates the vault
- inspects structure and link graph
- checkpoints git before and after the review
- applies safe structural fixes such as metadata normalization, missing section insertion, and low-risk `Related` enrichment
- reports merge or hub candidates for deeper semantic follow-up

After review:

1. Read the JSON report.
2. Inspect or refine any recommended merges or restructures.
3. Update `index.md` if the concept map changed materially.

## Capture Lessons from the Current Thread

1. Summarize the current thread into lesson candidates.
2. Ask for permission before any write.
3. On approval:
   - create a note under `_notes/codex/`
   - merge approved lessons into canonical pages
   - add cross-links so the new lessons join the graph
   - update `log.md`
   - refresh `index.md` if structure or major concepts changed

## References

- Vault layout and page contract: `references/vault-layout.md`
- Shell search patterns: `references/search-patterns.md`
- Maintenance and review guidance: `references/maintenance.md`
