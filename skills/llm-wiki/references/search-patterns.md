# Search Patterns

Prefer direct shell search over a CLI search wrapper.

## Find candidate areas

```bash
find "$LLM_WIKI_ROOT" -maxdepth 3 -type d
```

## Search titles, tags, aliases, and body text

```bash
rg -n "graph review|topic:kg|KG Review" "$LLM_WIKI_ROOT"
```

## Inspect a page header and scaffold quickly

```bash
sed -n '1,80p' "$LLM_WIKI_ROOT/path/to/page.md"
```

## Search headings only

```bash
rg -n "^## " "$LLM_WIKI_ROOT"
```

## Search for a stable page ID

```bash
rg -n '^id: "kg/graph-review"$' "$LLM_WIKI_ROOT"
```
