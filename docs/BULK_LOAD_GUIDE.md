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

## Choose the operation

| Situation | Workspace | Procedure |
| --- | --- | --- |
| First load of an approved note set | Empty registered candidate | Review a `folio_bulk_load.py` plan, then execute it without `--resume`. |
| New notes or changed content after a completed source-wiki ingest | Existing registered workspace | Export only the reviewed change paths, use `import_folio_snapshot.py --mode refresh`, then run the full intended manifest with `--resume --refresh-projection`. |
| Rename or deletion | Existing workspace | Use a separately reviewed identity-preserving workflow. The ordinary refresh procedure does not rename or delete files. |

An ordinary update reuses the existing registered workspace. Do not start a fresh workspace for a routine addition or content change. Keep source capture and wiki ingestion independent from Folio.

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

## Update an existing workspace after a wiki ingest

Use this procedure after the normal source-wiki ingest has completed and its transaction report identifies the new or modified Markdown paths. The source workflow remains authoritative. Do not infer the update set by scanning the vault. Review and approve the exact Folio update paths before exporting them. Keep each batch within the limits above.

### Prepare the update from the successful ingest result

The ingest workflow's completed apply result includes `operation_type` and
`changed_paths`. Use that result, along with the private complete-scope Folio
manifest already used for the workspace, to prepare the delta. This helper
reads the result and manifest only. It does not scan the vault or read note
bodies. Put the new output directory outside both the source vault and this
repository.

```bash
INGEST_RESULT="/private/path/to/completed-ingest-result.json"
FULL_MANIFEST="/private/path/to/folio-complete-scope.mdpaths"
POST_INGEST_DIR="${TMPDIR:-/tmp}/folio-post-ingest-OPERATION_ID"

uv run --python 3.12 python scripts/prepare_post_ingest_update.py \
  --ingest-result "$INGEST_RESULT" \
  --full-manifest "$FULL_MANIFEST" \
  --output-dir "$POST_INGEST_DIR" \
  --vault-root "$VAULT_ROOT"
```

The helper accepts only a successful `ingest` transaction result. It writes
owner-only batch manifests of at most 10 paths and a JSON summary. Review
`update_paths` before any source export. These are paths changed by the ingest
that already belong to Folio's complete scope. If `out_of_scope_markdown_paths`
is non-empty, stop and review whether each path should be added to the complete
scope manifest. Do not silently extend the scope. `other_changed_paths` records
catalog, log, ledger, raw-capture, and other paths that are outside the
complete-scope manifest. If `update_paths` is empty, the normal Folio note set
has no eligible changes and the update can be skipped.

Once the exact `update_paths` are approved, use each `delta-NNN.mdpaths` file
for the export and refresh steps below. After all delta batches succeed,
continue with the full-manifest projection rebuild and acceptance checks. A
failed or interrupted wiki ingest never starts a Folio update.

1. **Prepare the change set.** Include newly created and modified notes. Keep renames and deletions in a separate review because the importer does not remove old Folio files. Retain the complete intended Folio note set as a separate manifest for projection refresh and final verification.
2. **Prepare the private snapshot.** Put the exact approved delta paths in a manifest, then create and materialize an export bundle outside the source vault, Git, and synchronized folders. Review its exact paths, sizes, and hashes. Keep each delta batch within the exporter and importer limits.

   ```bash
   DELTA_MANIFEST="/path/to/reviewed-update-paths.txt"
   UPDATE_BUNDLE="${TMPDIR:-/tmp}/folio-update-bundle.json"
   UPDATE_SNAPSHOT="${TMPDIR:-/tmp}/folio-update-snapshot"

   uv run --python 3.12 python scripts/export_candidates.py \
     --vault "$VAULT_ROOT" \
     --candidates "$DELTA_MANIFEST" \
     --output "$UPDATE_BUNDLE"

   uv run --python 3.12 python scripts/materialize_export_bundle.py \
     --bundle "$UPDATE_BUNDLE" \
     --output "$UPDATE_SNAPSHOT"
   ```
3. **Confirm destination identity.** Select the existing registered Folio workspace. Read its current identity and `baseIRI`, check for ID drift, and confirm the target paths correspond to the intended existing resources. An update reuses the registered workspace. Do not create another workspace just to apply an ordinary update.
   Use the connected Folio MCP endpoint when it is available. If it is not, follow step 4 to start the headless daemon for this registered workspace and use its printed endpoint. Record whether the daemon was already running. Stop it after the update only when this run started it.
4. **Apply the change set.** Read the current Folio files at the approved paths and compare them with the private snapshots. For source notes with `address` or `id`, confirm that identifier matches Folio's current copy. When the source has no identifier, the importer requires Folio's current resource IRI to match the configured `baseIRI` plus the URL-encoded workspace path without `.md`. It checks that this IRI remains the same after writing. Approve replacing each Folio copy with its source snapshot. The importer has no plan-only mode and writes during this step. Run it with `--mode refresh`. It creates paths that do not yet exist and replaces existing paths only after the identity check. Review the report and require zero failures, uncertain outcomes, unattempted paths, readback mismatches, or validation findings.

   ```bash
   UPDATE_REPORT="${TMPDIR:-/tmp}/folio-update-report.json"

   uv run --python 3.12 python scripts/import_folio_snapshot.py \
     --endpoint "$ENDPOINT" \
     --workspace "$WORKSPACE_IRI" \
     --source-root "$UPDATE_SNAPSHOT" \
     --mode refresh \
     --report "$UPDATE_REPORT"
   ```

   The importer refuses to refresh an existing path when neither its stable source identifier nor its current Folio path IRI can be matched safely. It also refuses files above Folio's 1 MiB read limit. Pause those paths for a separately reviewed identity-safe update. Do not switch to `create` or `resume`, since those modes do not replace changed content.

5. **Rebuild the complete projection.** Prepare and review a plan for the complete intended note set, including unchanged notes. The plan reads only paths listed in that manifest.

   ```bash
   FULL_MANIFEST="/path/to/reviewed-complete-path-list.txt"
   FULL_PLAN="${TMPDIR:-/tmp}/folio-full-update-plan.json"
   UPDATE_RUN_REPORT="${TMPDIR:-/tmp}/folio-full-update-report.json"

   uv run --python 3.12 python scripts/folio_bulk_load.py \
     --vault-root "$VAULT_ROOT" \
     --manifest "$FULL_MANIFEST" \
     --plan "$FULL_PLAN"

   # Review the plan before executing it.
   uv run --python 3.12 python scripts/folio_bulk_load.py \
     --vault-root "$VAULT_ROOT" \
     --manifest "$FULL_MANIFEST" \
     --plan "$FULL_PLAN" \
     --endpoint "$ENDPOINT" \
     --workspace-iri "$WORKSPACE_IRI" \
     --resume \
     --refresh-projection \
     --execute \
     --report "$UPDATE_RUN_REPORT"
   ```

   Because the changed files have already been refreshed, `--resume` verifies them and unchanged files against the current source snapshot. It then rebuilds the path-to-IRI map and wikilink projection from the full set.
6. **Verify and close.** Require exact readbacks, complete path-to-IRI coverage, zero ID drift, the expected projection count and resolution statuses, and no new warning or violation findings. Keep the existing workspace selected only after these checks pass. Stop the daemon and unset its token.

Renames and deletions need a separately reviewed workflow. A path-based Folio IRI is accepted only when it exactly matches the existing path. Renaming a note therefore does not qualify as an ordinary content update.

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
