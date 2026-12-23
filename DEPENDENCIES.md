# Dependencies and requirements

## Python

- Python 3.12 is the supported runtime for the documented commands.
- `uv` manages Python and runs the scripts and tests.
- The project has no third-party Python package dependencies. Runtime code and tests use the Python standard library.
- `pyproject.toml` declares the supported Python range and an empty dependency list.

Run the test suite with:

```bash
uv run --python 3.12 python -m unittest discover -s tests
```

## Folio

The Folio CLI is installed separately and must be available as `folio` on `PATH` when using `scripts/folio-mcp-daemon.sh`. The workspace must be registered with the Folio instance. The MCP endpoint must expose the tools used by the loader, including `list_workspaces`, `select_workspace`, file read and write operations, `find_resources`, `list_drifted_ids`, `workspace_violations`, and `query_sparql`.

Folio is not installed or upgraded by this repository. Check Folio's `urn:semvia:mcp:start-here` resource before using MCP operations. The tool surface and compatible Folio release are not pinned by this project.

## Operating system tools

The Python scripts are cross-platform. The optional daemon helper targets macOS and Linux environments with Bash and common POSIX tools. Starting the helper requires `openssl` if generating a token with the documented command. A Folio installation that supports `folio serve`, `folio daemon status`, and `folio daemon stop` is required.

## Network and model requirements

The importer connects to the configured local Folio MCP endpoint. It does not require Python package downloads beyond Python provisioning by `uv`. Semantic retrieval evaluation requires an embedding model configured separately in Folio. This repository does not download, configure, or call a model provider.
