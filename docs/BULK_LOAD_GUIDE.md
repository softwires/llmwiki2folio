# Repeatable Folio bulk-load guide

This guide transfers selected Markdown notes into an isolated Folio workspace. The source remains authoritative and is never modified. The candidate workspace is a separate derivative.

## Requirements

- Python 3.12 and `uv`
- Folio CLI installed and available as `folio`
- A registered, isolated Folio candidate workspace
- A manifest with the exact source paths approved for this run
- A reviewed JSON-LD header context when notes have frontmatter that needs mapping
- A local Folio MCP endpoint for execution

See [Dependencies and requirements](../DEPENDENCIES.md) and [Data handling](DATA_HANDLING.md).

## 1. Prepare the manifest

Use a UTF-8 text file with one case-sensitive Markdown path per line, relative to the source vault root. Blank lines and lines beginning with `#` are ignored.

```text
wiki/concepts/Example topic.md
wiki/entities/Example device.md
inbox/Example capture.md
```

The manifest is the complete authorization boundary for source reads. Folder discovery is not used. Review and approve the complete path list before planning.

The current implementation supports up to 100 unique Markdown notes and 2 MiB total source content. It splits Folio writes into batches of no more than 10 notes or 2 MiB. Folio `read_file` and `grep` have a 1 MiB per-file read limit. Larger files require explicit acknowledgement and receive partial readback verification.

The exporter rejects absolute paths, traversal, hidden path components, symlinks, missing files, duplicate paths, and non-Markdown files.

## 2. Review a plan

Keep the plan outside the source vault. It includes local source paths, sizes, timestamps, stable frontmatter identifiers where available, and SHA-256 hashes.

```bash
VAULT_ROOT="/path/to/markdown-vault"
MANIFEST="/path/to/reviewed-paths.txt"
PLAN="/path/outside/vault/load-plan.json"

uv run --python 3.12 python scripts/folio_bulk_load.py \
  --vault-root "$VAULT_ROOT" \
  --manifest "$MANIFEST" \
  --plan "$PLAN"
```

Review the entire manifest, note counts, batch boundaries, sizes, and hashes. The loader rebuilds the plan before execution and stops if the source changed.

## 3. Prepare the workspace

Use a registered isolated candidate. Through Folio, inspect the candidate guidance and `sem.json`, confirm its exact workspace IRI, and record its configured `baseIRI`. Check that it is empty for a create-only load. Do not select or mutate a source vault as the target.

Review `context.jsonld` against the actual frontmatter fields in the approved notes. If it is absent, pass a reviewed context template. The loader creates the template through Folio before importing notes. An existing context is left unchanged.

## 4. Start the optional daemon

Set the root of the registered candidate workspace. Generate a temporary bearer token and keep it out of files and shell history.

```bash
export FOLIO_WORKSPACE="/path/to/registered-candidate"
export FOLIO_AUTH_TOKEN="$(openssl rand -hex 32)"
scripts/folio-mcp-daemon.sh start
```

Use the printed endpoint and the exact candidate IRI returned by Folio. The helper does not change a desktop default workspace.

## 5. Execute the reviewed plan

```bash
ENDPOINT="http://127.0.0.1:PORT/api/v1/mcp"
WORKSPACE_IRI="urn:semvia.fid:registered-workspace-id"
REPORT="/path/outside/vault/load-report.json"

uv run --python 3.12 python scripts/folio_bulk_load.py \
  --vault-root "$VAULT_ROOT" \
  --manifest "$MANIFEST" \
  --plan "$PLAN" \
  --endpoint "$ENDPOINT" \
  --workspace-iri "$WORKSPACE_IRI" \
  --report "$REPORT" \
  --execute
```

If needed, add `--context-template /path/to/reviewed-context.jsonld`. Add `--no-wikilink-projection` only when projection generation is not desired. The default projection path is `projection/obsidian-wikilinks.ttl`.

The loader uses Folio file tools for workspace changes. It imports with create-only behavior, verifies readbacks, checks workspace identity drift, builds a live path-to-IRI inventory, and validates the projection with SPARQL. Informational validation findings are recorded. Warning or violation findings fail the run.

## Projection and mapping behavior

Supported path-style Obsidian links include `[[wiki/entities/Example device.md]]` and `[[wiki/entities/Example device.md|Example device]]`. Basename-only links are not resolved. Heading, block, escaping, malformed, and unsupported links stop projection generation rather than being guessed.

Unresolved paths remain explicit projection resources and retain source edges. When the matching note is included in a later approved snapshot, regenerate the projection to link it to the current Folio resource IRI.

For notes without an H1 or non-empty frontmatter `title`, the Folio copy receives the filename stem as its title. The source file stays unchanged. Supported wikilinks in a YAML `related` list are normalized in the Folio copy only. The projection is generated from the source snapshot.

## Failure, resume, and updates

Folio commits writes one file at a time. If any write fails, has an uncertain outcome, remains unattempted, or adds validation findings, consider the candidate incomplete. Do not activate it.

After an interruption, inspect the candidate through Folio and compare it with the reviewed plan. `--resume` verifies existing files against the normalized snapshot and creates missing files. It does not overwrite existing files.

For an approved additive update, include the complete intended note set in the manifest, use `--resume`, and add `--refresh-projection`. Existing notes must match the snapshot. The loader replaces only an existing generated projection that has not changed since preflight.

Stop the daemon after the run and unset the token:

```bash
scripts/folio-mcp-daemon.sh stop
unset FOLIO_AUTH_TOKEN
```

## Acceptance checks

- Every manifest path has exactly one current Folio resource at the intended path.
- All readable note contents match their reviewed source snapshots after accounting only for Folio's generated path ID and documented normalization.
- The path-to-IRI inventory covers the snapshot without conflicting paths or ID drift.
- The projection record count matches the SPARQL result count.
- Resolved and unresolved edges match the reviewed snapshot and intended scope.
- Workspace validation has no warning or violation findings.
- The daemon is stopped after the run.

Promotion or regular MCP-session selection is a separate decision. Keep the candidate isolated until the acceptance checks pass.

## Optional semantic retrieval check

Semantic retrieval is separate from loading and projection. Folio embeddings are configured per workspace. After selecting a model or starting a daemon, give the workspace's vector index time to become ready before judging retrieval quality.

While indexing is underway, `search` can return `mode: keyword` even when the request asks for semantic or hybrid search. A vector readiness query can report that the model is indexing `0 of 0 chunks` during startup. These responses mean the semantic index is not ready yet. Keep the same workspace selected and retry the readiness query. Do not treat a keyword fallback as a completed semantic search test.

Run this read-only SPARQL probe through Folio and retry it if Folio reports that the model is off, indexing, or otherwise unavailable:

```sparql
PREFIX vec: <https://pkg.semvia.io/semvia/core/vector#>
SELECT ?document ?score WHERE {
  ?hit vec:query "synthetic retrieval readiness probe" ;
       vec:limit 1 ;
       vec:document ?document ;
       vec:score ?score .
}
```

After the probe succeeds, run the reviewed query set and inspect the returned `mode` along with result paths. The mode field reports what Folio actually ran. A `keyword` mode means semantic results were unavailable. Use the same workspace and model for comparisons.
