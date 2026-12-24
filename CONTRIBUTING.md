# Contributing

Bug reports, new failure cases for agent memory are welcome.

## Setup

```bash
pip install -e ".[dev]"
ruff check . && ruff format . && pytest -q
```

## Adding a situation

Add a branch to `build_case` in `src/memory_timeline/evaluate.py` and its name to `KINDS`. The expected answer must follow from the notes alone, so that every design has a fair chance.

## Commit messages

Use the imperative mood and keep the summary short, for example "Keep the old value when a temporary fact ends".
