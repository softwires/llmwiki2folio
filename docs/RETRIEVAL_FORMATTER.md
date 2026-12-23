# Folio search result formatter

`scripts/format_folio_search_results.py` is an optional presentation helper for one Folio `search` response. It does not change Folio's search ranking or index.

The formatter removes repeated hits with the same workspace path, keeping the first hit in Folio's result order. It returns separate `wiki`, `inbox`, `other`, `guidance`, and `pathless` arrays. The first result in the wiki and inbox arrays is the top result for that lane. Guidance and pathless resources stay available outside the content lanes.

Input must be one JSON object with a `hits` array. The script can read a file or standard input:

```bash
uv run --python 3.12 python scripts/format_folio_search_results.py folio-search.json
cat folio-search.json | uv run --python 3.12 python scripts/format_folio_search_results.py -
```

The path classifier treats `AGENTS.md` and files below `.claude/skills/` as guidance. Adjust that policy if a workspace uses different guidance paths.
