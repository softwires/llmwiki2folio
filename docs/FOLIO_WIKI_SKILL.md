# Folio wiki skill

This repository includes a reusable assistant skill at
[`skills/folio-wiki/SKILL.md`](../skills/folio-wiki/SKILL.md). It helps an
assistant choose between Folio semantic text search and read-only SPARQL based
on the user's question. It works across Folio workspaces by requiring the
assistant to inspect each selected workspace's own guidance and schema before
relying on vocabulary or identifiers.

## What it does

- Routes questions about meaning and prose to semantic search.
- Routes questions about exact classes, properties, titles, links, and counts
  to SPARQL.
- Splits mixed questions into the smallest useful search and graph queries.
- Checks the returned search mode and handles a brief startup indexing window
  with bounded, read-only retries.
- Keeps source-system architecture, provenance, and workspace-specific graph
  vocabulary separate from assumptions. Example note families and RDF terms
  must be confirmed in the active workspace.

The skill is read-only. It does not configure embeddings, change a workspace,
or modify source notes.

## Server lifecycle

When Folio MCP tools are already connected, the skill uses that server and
leaves it running. It never stops a server it did not start.

For a CLI-only session, the skill checks `folio daemon status` in the selected
workspace before starting anything. It reuses a running daemon. If the daemon
is `mid-shutdown`, it waits up to 30 seconds for the state to clear and avoids
starting a second server while the first is still stopping. When the daemon is
absent, the skill can use this repository's
[`scripts/folio-mcp-daemon.sh`](../scripts/folio-mcp-daemon.sh) helper.
If the helper reports that a daemon is already running, it is treated as
unowned and left running.

Starting the helper requires a registered workspace path and an authentication
token of at least 32 characters. Keep the token in a private, persistent shell
session for the whole query. The skill stops and verifies the daemon only when
it started that daemon, then clears the token. If it did not start the daemon,
it leaves it running. Starting a daemon does not dynamically add MCP tools to
an existing chat connection, so CLI-only sessions use Folio CLI operations
after startup.

## Install

Copy `skills/folio-wiki/SKILL.md` into the skills directory used by your
assistant, under a folder named `folio-wiki`. For Codex, the user-level path is
`~/.codex/skills/folio-wiki/SKILL.md`. For another assistant, use its documented
skill directory and preserve the `SKILL.md` filename and frontmatter. Restart
or refresh the assistant if it only discovers skills at startup.

The assistant also needs access to a Folio MCP server or the Folio CLI and a
selected workspace. CLI-only lifecycle management also requires the Folio
daemon commands and, when this repository helper is used, `openssl`. The skill
does not install Folio or create a connection.
See [Dependencies and requirements](../DEPENDENCIES.md) for the project's
Folio assumptions.

## Usage examples

### Find useful notes by meaning

Question:

> What approaches have I documented for keeping an offline-first app in sync?

The skill selects semantic search because the question asks about relevant
prose and may not correspond to a graph property. It sends the question as
the search text with semantic mode requested, checks the returned `mode`, and
reports relevant titles and paths. If Folio returns keyword mode while its
index is still starting, it performs a short readiness check and retries at
most twice. It reports a persistent fallback plainly.

### Find documents whose title contains a term

Question:

> Which documents have “sync” in their title?

If the active workspace exposes Dublin Core Terms as `dct`, the graph query is:

```sparql
PREFIX dct: <http://purl.org/dc/terms/>

SELECT ?document ?title WHERE {
  ?document dct:title ?title .
  FILTER(CONTAINS(LCASE(STR(?title)), "sync"))
}
```

The assistant confirms the active workspace's prefixes and title property
before running the query. If the property or prefix differs, it uses the
workspace's declared vocabulary instead of this example.

### List explicit links to a known resource

Question:

> Which documents explicitly reference the note “Offline sync design”?

First identify the target resource and its IRI from the active workspace's
schema and resource results. If the workspace exposes references as
`dct:references`, query the exact relation:

```sparql
PREFIX dct: <http://purl.org/dc/terms/>

SELECT ?source WHERE {
  ?source dct:references <WORKSPACE_TARGET_IRI> .
}
```

Replace `<WORKSPACE_TARGET_IRI>` with the exact IRI returned by Folio. This
answers which modeled graph resources point to that target. It does not claim
that every prose mention or unprojected Markdown link is represented.

### Ask a mixed question

Question:

> What does the wiki say about offline sync, and which notes link to its
> design page?

The skill runs semantic search for the prose question, then uses SPARQL for
the exact inbound-link question after resolving the design page's IRI. It
reports the two result types separately and does not infer a graph link from
similar wording in a search hit.

## Workspace adaptation

Before querying, read Folio's `urn:semvia:mcp:start-here` resource and follow
the workspace's current instructions. Inspect its schema and local namespaces
when a question mentions a class, property, or resource. A workspace backed by
a wiki may have useful page families and separate provenance ledgers. Another
workspace may use different structures entirely. Keep those facts in the
workspace context rather than baking them into this reusable skill.

Semantic search depends on an embedding model and vector index configured in
Folio. This skill detects and reports a keyword fallback, but does not enable
embeddings or alter Folio configuration.
