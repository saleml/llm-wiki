# Maintenance Guidance

Use simple shell commands for obvious operations:

## Move or rename a page

```bash
mv old/path/page.md new/path/page.md
```

After moving:

1. search for stale path-based Markdown links if any legacy pages still use them
2. inspect `index.md`
3. append a note to `log.md`

## Create a new category

```bash
mkdir -p "$LLM_WIKI_ROOT/new-category"
```

## Review workflow

Before automatic deep review:

```bash
git -C "$LLM_WIKI_ROOT" status --short
```

Run the review:

```bash
uv run llm-wiki review run --apply
```

Then inspect:

- the JSON report
- `git log --oneline --decorate -n 5`
- `index.md`
- `log.md`
