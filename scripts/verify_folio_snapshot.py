#!/usr/bin/env python3
"""Read Folio files and compare them with a private approved snapshot.

Run only through UV. Folio's generated path ID is removed for comparison.
The script does not mutate the source snapshot or Folio workspace.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

if __package__:
    from .collect_folio_inventory import load_notes
    from .folio_mcp_client import FolioMcpClient, FolioMcpError
else:
    from collect_folio_inventory import load_notes
    from folio_mcp_client import FolioMcpClient, FolioMcpError

MAX_READ_BYTES = 1 * 1024 * 1024
FRONTMATTER = re.compile(r"(?s)^---\n(.*?)\n---\n")
ID_LINE = re.compile(r"^id:\s*(.*?)\s*$")


def without_generated_id(content: str, workspace_path: str) -> str:
    """Remove only the Folio-added ID that matches this note's workspace path."""
    match = FRONTMATTER.match(content)
    if not match:
        return content
    expected_id = "/" + workspace_path.removesuffix(".md")
    lines = match.group(1).splitlines()
    kept: list[str] = []
    removed = False
    for line in lines:
        id_match = ID_LINE.match(line)
        value = id_match.group(1).strip().strip("\"'") if id_match else None
        if not removed and value == expected_id:
            removed = True
        else:
            kept.append(line)
    if not removed:
        return content
    body = content[match.end() :]
    if not kept:
        return body
    return "---\n" + "\n".join(kept) + "\n---\n" + body


def verify_snapshot(
    client: FolioMcpClient,
    workspace: str,
    source_root: Path,
    path_prefix: str = "",
) -> dict[str, Any]:
    root = source_root.resolve(strict=True)
    notes = load_notes(root, path_prefix)
    prefix = Path(path_prefix) if path_prefix else Path()
    client.initialize()
    client.read_start_here()
    workspaces = client.call_tool("list_workspaces", {}).get("workspaces", [])
    if not any(row.get("iri") == workspace for row in workspaces):
        raise FolioMcpError(f"workspace IRI is not registered: {workspace}")
    client.call_tool("select_workspace", {"workspace": workspace})

    mismatches: list[str] = []
    over_limit: list[str] = []
    for note in notes:
        workspace_path = note["path"]
        relative = Path(workspace_path).relative_to(prefix) if path_prefix else Path(workspace_path)
        source = root.joinpath(*relative.parts)
        size = source.stat().st_size
        if size > MAX_READ_BYTES:
            over_limit.append(workspace_path)
            continue
        current = client.call_tool("read_file", {"path": workspace_path}).get("content")
        expected = source.read_text(encoding="utf-8")
        if not isinstance(current, str) or without_generated_id(current, workspace_path) != expected:
            mismatches.append(workspace_path)

    return {
        "format": "folio-snapshot-verification.v1",
        "workspace": workspace,
        "checked": len(notes) - len(over_limit),
        "mismatches": mismatches,
        "over_folio_read_limit": over_limit,
        "ok": not mismatches and not over_limit,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="Folio MCP endpoint URL")
    parser.add_argument("--workspace", required=True, help="Registered workspace IRI")
    parser.add_argument("--source-root", type=Path, required=True, help="Approved snapshot root")
    parser.add_argument("--path-prefix", default="", help="Workspace-relative folder containing the snapshot")
    args = parser.parse_args()
    try:
        result = verify_snapshot(
            FolioMcpClient(args.endpoint), args.workspace, args.source_root, args.path_prefix
        )
    except (OSError, UnicodeError, ValueError, FolioMcpError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
