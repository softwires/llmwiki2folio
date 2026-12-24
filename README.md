# LLM Wiki to Folio

Utilities for loading a reviewed set of Markdown notes into an isolated [Folio](https://semvia.io/folio) workspace, Semvia's desktop knowledge-graph app. The workflow preserves source files, checks content before and after transfer, maps current Folio resource identities, and can project supported Obsidian path wikilinks into the workspace graph.

The source vault remains authoritative. This project creates or updates a separate Folio derivative. It does not write Folio changes back to the source vault.

## What is included

- A manifest-based planner and one-way bulk loader
- A headless Folio MCP daemon helper
- MCP helpers for importing and verifying note snapshots
- A validated export-bundle materializer for private refresh snapshots
- A post-ingest planner that derives private, reviewable Folio delta manifests from successful wiki-ingest results
- Path-to-IRI inventory and stable identity-map builders
- A deterministic Obsidian wikilink projection generator
- A result formatter that deduplicates search sections and separates wiki and inbox results
- Synthetic unit tests

## Requirements

See [Dependencies and requirements](DEPENDENCIES.md). The Python tools use only the standard library. Python 3.12 and `uv` are required for the documented commands. Folio must be installed separately.

## Quick workflow

1. Make a plain-text manifest with one exact, case-sensitive Markdown path relative to the source vault per line. Review and approve every path before running an export.
2. Register an isolated Folio candidate workspace. Confirm its identity and configured `baseIRI` through Folio.
3. Plan the load and review the plan, hashes, sizes, and batch boundaries.
4. Start the optional headless MCP daemon, execute the reviewed plan, then stop the daemon.
5. Review the report and require exact readbacks, a complete identity inventory, valid projection results, no ID drift, and no warning or violation findings.

The [bulk-load guide](docs/BULK_LOAD_GUIDE.md) explains both first-time loads into an empty candidate and approved updates to an existing workspace. After a successful wiki ingest, `scripts/prepare_post_ingest_update.py` can use its transaction result to prepare private delta manifests for review. It does not scan the vault or read note bodies. The guide also covers recovery, limits, and optional semantic-search readiness.

## Plan an import

```bash
VAULT_ROOT="/path/to/markdown-vault"
MANIFEST="/path/to/reviewed-paths.txt"
PLAN="/path/outside/vault/load-plan.json"

uv run --python 3.12 python scripts/folio_bulk_load.py \
  --vault-root "$VAULT_ROOT" \
  --manifest "$MANIFEST" \
  --plan "$PLAN"
```

Review the plan before execution. The loader rechecks the manifest and source hashes before making Folio writes.

## Test

```bash
uv run --python 3.12 python -m unittest discover -s tests
```

## Data handling

Do not commit note bodies, source snapshots, private path manifests, local Folio configuration, workspace identifiers, authentication tokens, or generated run reports. Treat plans and reports as potentially sensitive because they may contain local paths and stable note identifiers. See [Data handling](docs/DATA_HANDLING.md).

## Licensing

- Source code: [PolyForm Noncommercial License 1.0.0](LICENSES/PolyForm-Noncommercial-1.0.0.txt).
- Creative assets: [Creative Commons BY-NC 4.0](LICENSES/CC-BY-NC-4.0.txt).

Personal and noncommercial use is permitted. Commercial use requires prior written permission
from the copyright holder.

For commercial licensing, please contact the author.

The reusable [Folio wiki skill](docs/FOLIO_WIKI_SKILL.md) helps an assistant choose semantic search for prose questions and SPARQL for exact graph questions. It adapts to the selected workspace's own schema and documents installation and usage examples.
