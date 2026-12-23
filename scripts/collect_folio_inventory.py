#!/usr/bin/env python3
"""Collect a current Markdown path/IRI inventory from a Folio MCP session.

The input snapshot should contain only the reviewed Markdown notes. The
collector never mutates the Folio workspace. It selects the requested
registered workspace, reads its configured base IRI, refuses ID drift, and
queries Folio once for each note's title or explicit label override.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse

try:
    from .folio_mcp_client import FolioMcpClient, FolioMcpError
except ImportError:
    from folio_mcp_client import FolioMcpClient, FolioMcpError
# Keep one bounded inventory call below the workspace's 2 MiB source budget
# while supporting a full 55-note wiki snapshot in one deterministic map.
MAX_FILES = 100
MAX_BYTES = 2 * 1024 * 1024
H1 = re.compile(r"(?m)^#\s+(.+?)\s*$")
FRONTMATTER = re.compile(r"(?s)^---\n(.*?)\n---\n")
FRONTMATTER_TITLE = re.compile(r"(?m)^title:\s*(.*?)\s*$")




def workspace_relative_path(path: Path, root: Path, prefix: str) -> str:
    relative = path.relative_to(root).as_posix()
    return posixpath.join(prefix, relative) if prefix else relative


def note_title(content: str, workspace_path: str) -> str:
    """Use the H1 or frontmatter title, falling back to the Markdown filename."""
    heading = H1.search(content)
    if heading:
        return heading.group(1).strip()
    frontmatter = FRONTMATTER.match(content)
    if frontmatter:
        title = FRONTMATTER_TITLE.search(frontmatter.group(1))
        if title:
            value = title.group(1).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1].strip()
            if value:
                return value
    return PurePosixPath(workspace_path).stem


def load_notes(source_root: Path, path_prefix: str) -> list[dict[str, str]]:
    root = source_root.resolve(strict=True)
    if source_root.is_symlink() or not root.is_dir():
        raise ValueError("source root must be a non-symlink directory")
    prefix_path = PurePosixPath(path_prefix) if path_prefix else PurePosixPath()
    if prefix_path.is_absolute() or any(part in {".", ".."} for part in prefix_path.parts):
        raise ValueError(f"unsafe workspace path prefix: {path_prefix!r}")
    prefix = "" if str(prefix_path) == "." else prefix_path.as_posix().strip("/")
    files = sorted(root.rglob("*.md"), key=lambda path: path.relative_to(root).as_posix())
    if not files:
        raise ValueError("source snapshot contains no Markdown files")
    if len(files) > MAX_FILES:
        raise ValueError(f"source snapshot has {len(files)} notes, above the {MAX_FILES}-note limit")
    total_bytes = 0
    notes: list[dict[str, str]] = []
    for path in files:
        if path.is_symlink():
            raise ValueError(f"symlink in source snapshot: {path.relative_to(root).as_posix()}")
        content = path.read_text(encoding="utf-8")
        total_bytes += path.stat().st_size
        workspace_path = workspace_relative_path(path, root, prefix)
        notes.append(
            {
                "path": workspace_path,
                "query": note_title(content, workspace_path),
            }
        )
    if total_bytes > MAX_BYTES:
        raise ValueError(f"source snapshot is {total_bytes} bytes, above the {MAX_BYTES}-byte limit")
    return notes


def load_overrides(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("title overrides must be a JSON object mapping workspace paths to query text")
    overrides: dict[str, str] = {}
    for key, text in value.items():
        if not isinstance(key, str) or not key or not isinstance(text, str) or not text.strip():
            raise ValueError("each title override needs a non-empty path and query text")
        overrides[key] = text.strip()
    return overrides


def collect_inventory(
    client: FolioMcpClient,
    workspace_iri: str,
    notes: list[dict[str, str]],
    title_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    client.initialize()
    client.read_start_here()

    workspace_result = client.call_tool("list_workspaces", {})
    workspaces = workspace_result.get("workspaces", [])
    if not any(item.get("iri") == workspace_iri for item in workspaces):
        raise FolioMcpError(f"workspace IRI is not registered with this Folio instance: {workspace_iri}")
    client.call_tool("select_workspace", {"workspace": workspace_iri})

    sem_result = client.call_tool("read_file", {"path": "sem.json"})
    try:
        sem_package = json.loads(sem_result["content"])
    except (KeyError, json.JSONDecodeError, TypeError) as exc:
        raise FolioMcpError("could not read or parse the selected workspace's sem.json") from exc
    base_iri = sem_package.get("baseIRI")
    parsed_base = urlparse(base_iri) if isinstance(base_iri, str) else None
    if not parsed_base or parsed_base.scheme not in {"http", "https"} or not parsed_base.netloc:
        raise FolioMcpError("selected workspace sem.json has no valid HTTP(S) baseIRI")

    drift = client.call_tool("list_drifted_ids", {})
    drifted = drift.get("documents", [])
    if drifted:
        paths = [item.get("path", "(unknown path)") for item in drifted]
        raise FolioMcpError(
            "Folio reports ID drift. Review or repair it through Folio, then collect a fresh inventory. "
            + ", ".join(paths)
        )

    overrides = title_overrides or {}
    resources_by_path: dict[str, dict[str, str]] = {}
    for note in notes:
        path = note["path"]
        query_text = overrides.get(path, note["query"])
        result = client.call_tool("find_resources", {"text": query_text, "limit": 20})
        rows = result.get("resources", [])
        matches = [
            row
            for row in rows
            if row.get("path") == path
            and row.get("iri")
        ]
        iris = {row["iri"] for row in matches}
        if len(iris) != 1:
            if not iris:
                raise FolioMcpError(
                    f"find_resources found no Markdown resource at {path!r} for query {query_text!r}"
                )
            raise FolioMcpError(f"find_resources returned conflicting IRIs for path {path!r}: {sorted(iris)}")
        selected = next((row for row in matches if row.get("type") == "MarkdownDocument"), matches[0])
        if selected.get("type") != "MarkdownDocument":
            file_result = client.call_tool("read_file", {"path": path})
            content = file_result.get("content")
            actual_title = note_title(content, path) if isinstance(content, str) else None
            if actual_title != note["query"]:
                raise FolioMcpError(
                    f"find_resources matched a non-document resource at {path!r}, but read_file did not confirm "
                    f"the snapshot title {note['query']!r}"
                )
        prior = resources_by_path.get(path)
        resource = {key: selected[key] for key in ("label", "iri", "type", "path") if key in selected}
        if prior is not None and prior != resource:
            raise FolioMcpError(f"duplicate snapshot paths resolve to different Folio resources: {path}")
        resources_by_path[path] = resource

    return {
        "format": "folio-live-inventory.v1",
        "workspace": workspace_iri,
        "baseIRI": base_iri,
        "count": len(resources_by_path),
        "resources": [resources_by_path[path] for path in sorted(resources_by_path)],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="Folio MCP endpoint URL")
    parser.add_argument("--workspace", required=True, help="Registered workspace IRI from list_workspaces")
    parser.add_argument("--source-root", type=Path, required=True, help="Root of the approved Markdown snapshot")
    parser.add_argument("--path-prefix", default="", help="Workspace-relative folder containing the snapshot")
    parser.add_argument(
        "--title-overrides",
        type=Path,
        help="Optional JSON object mapping workspace paths to exact Folio find_resources query text",
    )
    args = parser.parse_args()
    try:
        notes = load_notes(args.source_root, args.path_prefix)
        overrides = load_overrides(args.title_overrides)
        unexpected = set(overrides) - {note["path"] for note in notes}
        if unexpected:
            raise ValueError(f"title override has paths outside this snapshot: {sorted(unexpected)}")
        result = collect_inventory(FolioMcpClient(args.endpoint), args.workspace, notes, overrides)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, FolioMcpError) as exc:
        print(f"collect_folio_inventory: {exc}", file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
