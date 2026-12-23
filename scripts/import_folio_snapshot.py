#!/usr/bin/env python3
"""Create, refresh, or resume an approved Markdown snapshot in Folio.

Each Folio write commits separately, so the JSON report lists every committed,
failed, uncertain, and unattempted path.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

try:
    from .collect_folio_inventory import load_notes, note_title
    from .folio_mcp_client import FolioMcpClient, FolioMcpError
    from .verify_folio_snapshot import without_generated_id
except ImportError:
    from collect_folio_inventory import load_notes, note_title
    from folio_mcp_client import FolioMcpClient, FolioMcpError
    from verify_folio_snapshot import without_generated_id


FOLIO_READ_LIMIT_BYTES = 1 * 1024 * 1024
MAX_IMPORT_FILES = 10
IDENTIFIER_LINE = re.compile(r"(?m)^(address|id):\s*([^\s#][^\n]*)\s*$")


def load_snapshot(source_root: Path, path_prefix: str) -> list[dict[str, str]]:
    if source_root.is_symlink():
        raise ValueError("source root must not be a symlink")
    root = source_root.resolve(strict=True)
    notes = load_notes(root, path_prefix)
    if len(notes) > MAX_IMPORT_FILES:
        raise ValueError(f"source snapshot has {len(notes)} notes, above the {MAX_IMPORT_FILES}-note import limit")
    records: list[dict[str, str]] = []
    prefix = Path(path_prefix) if path_prefix else Path()
    for note in notes:
        workspace_path = Path(note["path"])
        relative = workspace_path.relative_to(prefix) if path_prefix else workspace_path
        source = root.joinpath(*relative.parts)
        content = source.read_text(encoding="utf-8")
        records.append({"path": note["path"], "content": content})
    return records


def prepare_workspace(client: FolioMcpClient, workspace_iri: str) -> str:
    client.initialize()
    client.read_start_here()
    workspaces = client.call_tool("list_workspaces", {}).get("workspaces", [])
    if not any(item.get("iri") == workspace_iri for item in workspaces):
        raise FolioMcpError(f"workspace IRI is not registered with this Folio instance: {workspace_iri}")
    client.call_tool("select_workspace", {"workspace": workspace_iri})
    sem_result = client.call_tool("read_file", {"path": "sem.json"})
    try:
        sem_package = json.loads(sem_result["content"])
    except (KeyError, json.JSONDecodeError, TypeError) as exc:
        raise FolioMcpError("could not read or parse the selected workspace's sem.json") from exc
    if not isinstance(sem_package, dict):
        raise FolioMcpError("selected workspace sem.json is not a JSON object")
    drift = client.call_tool("list_drifted_ids", {}).get("documents", [])
    if drift:
        paths = [item.get("path", "(unknown path)") for item in drift]
        raise FolioMcpError("Folio reports ID drift. Repair and rerun before import. " + ", ".join(paths))
    base_iri = sem_package.get("baseIRI")
    if not isinstance(base_iri, str) or not base_iri:
        raise FolioMcpError("selected workspace sem.json has no valid baseIRI")
    return base_iri


def stable_identifier(content: str) -> tuple[str, str] | None:
    if not content.startswith("---\n"):
        return None
    header = content.split("\n---", 1)[0]
    identifiers = {key: value.strip().strip("\"'") for key, value in IDENTIFIER_LINE.findall(header)}
    field = "address" if identifiers.get("address") else "id" if identifiers.get("id") else None
    value = identifiers.get(field) if field else None
    return (field, value) if field and value else None


def path_identifier(path: str) -> tuple[str, str]:
    if not path.endswith(".md"):
        raise ValueError(f"workspace note path must end in .md: {path}")
    return ("id", "/" + path.removesuffix(".md"))


def resource_iri(client: FolioMcpClient, path: str, title: str) -> str:
    result = client.call_tool("find_resources", {"text": title, "limit": 20})
    matches = {
        row.get("iri")
        for row in result.get("resources", [])
        if row.get("path") == path and row.get("iri")
    }
    if len(matches) != 1:
        raise FolioMcpError(f"cannot identify exactly one Folio resource at {path!r}: {sorted(matches)}")
    return next(iter(matches))


def expected_path_iri(base_iri: str, path: str) -> str:
    return base_iri.rstrip("/") + "/" + quote(path.removesuffix(".md"), safe="/")


def existing_snapshot_paths(
    client: FolioMcpClient,
    notes: list[dict[str, str]],
    base_iri: str,
) -> dict[str, str]:
    result = client.call_tool("glob_files", {"patterns": "**/*.md", "limit": 2000})
    if result.get("truncated"):
        raise FolioMcpError("workspace Markdown inventory was truncated; refusing refresh")
    existing = {item.get("path") for item in result.get("matches", []) if item.get("type") == "file"}
    overlapping = sorted(existing.intersection(note["path"] for note in notes))
    iris: dict[str, str] = {}
    for path in overlapping:
        try:
            current = client.call_tool("read_file", {"path": path}).get("content")
        except FolioMcpError as exc:
            raise FolioMcpError(f"cannot safely verify existing note {path}: {exc}") from exc
        if not isinstance(current, str):
            raise FolioMcpError(f"Folio returned no text for existing note {path}")
        target = next(note for note in notes if note["path"] == path)
        current_address = stable_identifier(current)
        snapshot_address = stable_identifier(target["content"])
        current_iri = resource_iri(client, path, note_title(current, path))
        if snapshot_address and current_address != snapshot_address:
            raise FolioMcpError(
                f"stable identity mismatch at {path}; existing={current_address!r}, "
                f"expected={snapshot_address!r}"
            )
        if not snapshot_address:
            expected_iri = expected_path_iri(base_iri, path)
            if current_address not in {None, path_identifier(path)} or current_iri != expected_iri:
                raise FolioMcpError(
                    f"path identity mismatch at {path}; existing_id={current_address!r}, "
                    f"existing_iri={current_iri!r}, expected_iri={expected_iri!r}"
                )
        iris[path] = current_iri
        if len(current.encode("utf-8")) > FOLIO_READ_LIMIT_BYTES:
            raise FolioMcpError(f"cannot safely refresh {path}; Folio read_file is limited to 1 MiB")
    return iris


def matching_resume_paths(client: FolioMcpClient, notes: list[dict[str, str]]) -> set[str]:
    result = client.call_tool("glob_files", {"patterns": "**/*.md", "limit": 2000})
    if result.get("truncated"):
        raise FolioMcpError("workspace Markdown inventory was truncated; refusing resume")
    existing = {item.get("path") for item in result.get("matches", []) if item.get("type") == "file"}
    expected_by_path = {note["path"]: note["content"] for note in notes}
    overlapping = sorted(existing.intersection(expected_by_path))
    for path in overlapping:
        try:
            current = client.call_tool("read_file", {"path": path}).get("content")
        except FolioMcpError as exc:
            raise FolioMcpError(f"cannot safely verify existing note {path}: {exc}") from exc
        if not isinstance(current, str):
            raise FolioMcpError(f"Folio returned no text for existing note {path}")
        if len(current.encode("utf-8")) > FOLIO_READ_LIMIT_BYTES:
            raise FolioMcpError(f"cannot safely resume {path}; Folio read_file is limited to 1 MiB")
        if without_generated_id(current, path) != expected_by_path[path]:
            raise FolioMcpError(f"existing note differs from the reviewed snapshot at {path}; refusing resume")
    return set(overlapping)


def import_snapshot(
    client: FolioMcpClient,
    workspace_iri: str,
    notes: list[dict[str, str]],
    mode: str = "create",
) -> dict[str, Any]:
    base_iri = prepare_workspace(client, workspace_iri)
    if mode == "refresh":
        existing_iris = existing_snapshot_paths(client, notes, base_iri)
        existing = set(existing_iris)
    elif mode == "resume":
        existing_iris = {}
        existing = matching_resume_paths(client, notes)
    else:
        existing_iris = {}
        existing = set()
    results: list[dict[str, Any]] = []
    for index, note in enumerate(notes):
        path = note["path"]
        if mode == "resume" and path in existing:
            results.append({"path": path, "operation": "read_file", "status": "verified_existing"})
            continue
        operation = "write_file" if path in existing else "create_file"
        try:
            result = client.call_tool(operation, {"path": path, "content": note["content"]})
        except FolioMcpError as exc:
            message = str(exc)
            if message.startswith("MCP request tools/call failed:") or "returned no structured content" in message:
                results.append({"path": path, "operation": operation, "status": "outcome_unknown", "error": message})
                for remaining in notes[index + 1 :]:
                    results.append({"path": remaining["path"], "status": "not_attempted"})
                break
            results.append({"path": path, "operation": operation, "status": "failed", "error": message})
            continue

        if result.get("path") != path or result.get("status") != "committed":
            results.append(
                {
                    "path": path,
                    "operation": operation,
                    "status": "outcome_unknown",
                    "error": f"unexpected Folio mutation result: status={result.get('status')!r}, path={result.get('path')!r}",
                }
            )
            for remaining in notes[index + 1 :]:
                results.append({"path": remaining["path"], "status": "not_attempted"})
            break

        validation = result.get("validation")
        if not isinstance(validation, dict) or "new_total" not in validation:
            status = "committed_unvalidated"
            finding_count = 0
        else:
            finding_count = validation.get("new_total", 0)
            status = "committed_with_findings" if finding_count else "committed"
        entry: dict[str, Any] = {
            "path": path,
            "operation": operation,
            "status": status,
            "etag": result.get("etag"),
        }
        try:
            readback = client.call_tool("read_file", {"path": path}).get("content")
        except FolioMcpError as exc:
            readback = None
            entry["status"] = "committed_unvalidated"
            entry["error"] = f"Folio committed the file but readback failed: {exc}"
        expected_identifier = stable_identifier(note["content"])
        if not isinstance(readback, str):
            if "error" not in entry:
                entry["status"] = "committed_unvalidated"
                entry["error"] = "Folio committed the file but returned no text on readback"
        elif expected_identifier and stable_identifier(readback) != expected_identifier:
            entry["status"] = "committed_unvalidated"
            entry["error"] = (
                "Folio committed the file but its stable identity changed on readback: "
                f"expected={expected_identifier!r}, observed={stable_identifier(readback)!r}"
            )
        elif not expected_identifier and stable_identifier(readback) not in {None, path_identifier(path)}:
            entry["status"] = "committed_unvalidated"
            entry["error"] = (
                "Folio committed the file but returned an unexpected path identity: "
                f"{stable_identifier(readback)!r}"
            )
        elif without_generated_id(readback, path) != note["content"]:
            entry["status"] = "committed_unvalidated"
            entry["error"] = "Folio committed the file but readback differs from the reviewed snapshot"
        if entry["status"] != "committed_unvalidated":
            try:
                observed_iri = resource_iri(client, path, note_title(note["content"], path))
                previous_iri = existing_iris.get(path)
                expected_iri = previous_iri
                if expected_iri is None and not expected_identifier:
                    expected_iri = expected_path_iri(base_iri, path)
                if expected_iri is not None and observed_iri != expected_iri:
                    entry["status"] = "committed_unvalidated"
                    entry["error"] = (
                        "Folio committed the file but its resource IRI changed: "
                        f"expected={expected_iri!r}, observed={observed_iri!r}"
                    )
            except FolioMcpError as exc:
                entry["status"] = "committed_unvalidated"
                entry["error"] = f"Folio committed the file but IRI readback failed: {exc}"
        content_bytes = note["content"].encode("utf-8")
        if len(content_bytes) > FOLIO_READ_LIMIT_BYTES:
            entry["folio_read_limit_warning"] = (
                f"{len(content_bytes)} bytes exceeds Folio's 1 MiB read_file/grep limit"
            )
        if finding_count:
            entry["validation"] = validation
        elif entry["status"] == "committed_unvalidated" and "error" not in entry:
            entry["error"] = "Folio committed the file but returned no validation impact"
        results.append(entry)

    failed = sum(item["status"] == "failed" for item in results)
    unknown = sum(item["status"] == "outcome_unknown" for item in results)
    unattempted = sum(item["status"] == "not_attempted" for item in results)
    with_findings = sum(item["status"] == "committed_with_findings" for item in results)
    unvalidated = sum(item["status"] == "committed_unvalidated" for item in results)
    verified_existing = sum(item["status"] == "verified_existing" for item in results)
    successful = {"committed", "committed_with_findings", "committed_unvalidated"}
    committed = sum(item["status"] in successful for item in results)
    created = sum(item.get("operation") == "create_file" and item["status"] in successful for item in results)
    updated = sum(item.get("operation") == "write_file" and item["status"] in successful for item in results)
    return {
        "format": "folio-import-report.v1",
        "mode": mode,
        "workspace": workspace_iri,
        "requested": len(notes),
        "committed": committed,
        "created": created,
        "updated": updated,
        "verified_existing": verified_existing,
        "failed": failed,
        "outcome_unknown": unknown,
        "not_attempted": unattempted,
        "committed_with_findings": with_findings,
        "committed_unvalidated": unvalidated,
        "ok": not (failed or unknown or unattempted or with_findings or unvalidated),
        "results": results,
    }


def write_report(path: Path, report: dict[str, Any]) -> None:
    output = path.expanduser().resolve(strict=False)
    if output.exists():
        raise ValueError("report must be a new file")
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="Folio MCP endpoint URL")
    parser.add_argument("--workspace", required=True, help="Registered workspace IRI from list_workspaces")
    parser.add_argument("--source-root", type=Path, required=True, help="Root of the approved Markdown snapshot")
    parser.add_argument("--path-prefix", default="", help="Workspace-relative folder containing the snapshot")
    parser.add_argument(
        "--mode",
        choices=("create", "refresh", "resume"),
        default="create",
        help="create files, refresh matching source or path identities, or resume by verifying existing content",
    )
    parser.add_argument("--report", type=Path, help="Optional new JSON report path outside the source snapshot")
    args = parser.parse_args()
    try:
        notes = load_snapshot(args.source_root, args.path_prefix)
        report = import_snapshot(FolioMcpClient(args.endpoint), args.workspace, notes, mode=args.mode)
        if args.report:
            write_report(args.report, report)
    except (OSError, UnicodeError, ValueError, FolioMcpError) as exc:
        failure_report = {"format": "folio-import-report.v1", "ok": False, "error": str(exc)}
        if args.report:
            try:
                write_report(args.report, failure_report)
            except (OSError, ValueError) as report_error:
                failure_report["report_write_error"] = str(report_error)
        print(json.dumps(failure_report, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
