# llm-wiki

`llm-wiki` is a pluggable Codex knowledge-base harness:

- a narrow Python CLI for fragile semantic operations
- an installable Codex skill for ingest, query, thread capture, and review workflows
- a separate live vault selected with `LLM_WIKI_ROOT` or `--vault`

## Install

```bash
uv sync
```

Run the CLI from this repo with:

```bash
uv run llm-wiki --help
```

## Install the Skill

Symlink the skill into your local Codex skills directory:

```bash
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
ln -sfn "$(pwd)/skills/llm-wiki" "${CODEX_HOME:-$HOME/.codex}/skills/llm-wiki"
```

## Test

```bash
uv run pytest
```
