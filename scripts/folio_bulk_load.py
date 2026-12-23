#!/usr/bin/env python3
"""Run a reviewed Markdown bulk load into one registered Folio workspace.

Plan mode reads only the explicit manifest and records file metadata and
hashes. Execute mode checks the plan again, writes notes through Folio,
verifies them, builds a path-to-IRI inventory, and optionally writes the
Obsidian wikilink projection. Run with UV.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlparse

try:
    from .build_folio_identity_map import build_identity_map
    from .collect_folio_inventory import collect_inventory, load_notes
    from .export_candidates import MAX_BYTES, MAX_FILES, approved_paths, checked_file, make_bundle_from_paths
    from .folio_mcp_client import FolioMcpClient, FolioMcpError
    from .import_folio_snapshot import import_snapshot
    from .project_wikilinks import generate_projection, target_path
    from .verify_folio_snapshot import verify_snapshot, without_generated_id
except ImportError:
    from build_folio_identity_map import build_identity_map
    from collect_folio_inventory import collect_inventory, load_notes
    from export_candidates import MAX_BYTES, MAX_FILES, approved_paths, checked_file, make_bundle_from_paths
    from folio_mcp_client import FolioMcpClient, FolioMcpError
    from import_folio_snapshot import import_snapshot
    from project_wikilinks import generate_projection, target_path
    from verify_folio_snapshot import verify_snapshot, without_generated_id


PLAN_FORMAT = "folio-bulk-load-plan.v1"
MAX_BULK_MANIFEST_FILES = 100
FRONTMATTER = re.compile(r"(?s)^---\n.*?\n---\n")
PROJECTION_RECORD = re.compile(r"(?m)^<[^>]+> a linkproj:ObsidianWikiLinkProjection ;$")
RELATED_LIST_LINK = re.compile(r'''^(?P<prefix>[ \t]*-[ \t]*)(?P<quote>["']?)\[\[(?P<target>[^\]\r\n]+)\]\](?P=quote)[ \t]*(?P<newline>\r?\n)?$''')
H1_TITLE = re.compile(r"(?m)^#\s+\S.*$")
FRONTMATTER_TITLE = re.compile(r"(?m)^title:[ \t]*(?P<value>[^\r\n]*)$")


def split_batches(vault: Path, paths: list[str]) -> list[list[str]]:
    batches: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    for relative in paths:
        source = checked_file(vault, relative)
        size = source.stat().st_size
        if size > MAX_BYTES:
            raise ValueError(f"one Markdown file exceeds the {MAX_BYTES}-byte per-call limit: {relative}")
        if current and (len(current) >= MAX_FILES or current_bytes + size > MAX_BYTES):
            batches.append(current)
            current, current_bytes = [], 0
        current.append(relative)
        current_bytes += size
    if current:
        batches.append(current)
    return batches


def plan_export(vault: Path, manifest: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    root = vault.resolve(strict=True)
    paths = approved_paths(manifest, max_files=MAX_BULK_MANIFEST_FILES)
    groups = split_batches(root, paths)
    bundles = [make_bundle_from_paths(root, group) for group in groups]
    batches: list[dict[str, Any]] = []
    all_records: list[dict[str, Any]] = []
    for index, bundle in enumerate(bundles, start=1):
        records = bundle["records"]
        all_records.extend(records)
        batches.append({
            "index": index,
            "count": len(records),
            "total_bytes": bundle["total_bytes"],
            "paths": [record["source_path"] for record in records],
        })
    plan = {
        "format": PLAN_FORMAT,
        "vault_root": str(root),
        "manifest": str(manifest.resolve(strict=True)),
        "prepared_at": bundles[0]["prepared_at"],
        "count": len(all_records),
        "total_bytes": sum(record["size_bytes"] for record in all_records),
        "batches": batches,
        "records": [
            {key: record[key] for key in (
                "source_path", "stable_id", "stable_id_field", "title", "size_bytes",
                "folio_read_limit_exceeded", "mtime_ns", "sha256",
            )}
            for record in all_records
        ],
    }
    return plan, bundles


def write_json_new(path: Path, payload: dict[str, Any]) -> None:
    output = path.expanduser().resolve(strict=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def read_optional_file(client: FolioMcpClient, path: str) -> str | None:
    try:
        return client.call_tool("read_file", {"path": path}).get("content")
    except FolioMcpError as error:
        if "not found at path" in str(error):
            return None
        raise


def validate_workspace_path(path: str, expected_suffix: str | None = None) -> str:
    if "\\" in path:
        raise ValueError(f"workspace path must use POSIX separators: {path!r}")
    relative = PurePosixPath(path)
    if relative.is_absolute() or any(part in {"", ".", ".."} or part.startswith(".") for part in relative.parts):
        raise ValueError(f"unsafe workspace path: {path!r}")
    if expected_suffix and relative.suffix.lower() != expected_suffix:
        raise ValueError(f"workspace path must end with {expected_suffix}: {path!r}")
    return relative.as_posix()


def notes_with_prefix(records: list[dict[str, Any]], path_prefix: str) -> list[dict[str, str]]:
    prefix = path_prefix.strip("/")
    return [
        {"path": f"{prefix}/{record['source_path']}" if prefix else record["source_path"], "content": record["content"]}
        for record in records
    ]


def normalize_folio_header_links(content: str, source_path: str, path_prefix: str = "") -> str:
    """Add a filename title when missing and normalize ``related`` link paths.

    The source snapshot remains untouched. This projection is used only for
    the Folio copy, where JSON-LD ``@type: @id`` expects an IRI or a relative
    resource path rather than Obsidian's ``[[...]]`` spelling.
    """
    if not H1_TITLE.search(content):
        frontmatter = FRONTMATTER.match(content)
        existing_title = FRONTMATTER_TITLE.search(frontmatter.group(1)) if frontmatter else None
        title_value = existing_title.group("value").strip().strip("\"'") if existing_title else ""
        if not title_value:
            generated_title = json.dumps(PurePosixPath(source_path).stem, ensure_ascii=False)
            if frontmatter:
                lines = content.splitlines(keepends=True)
                close_index = next(
                    (index for index in range(1, len(lines)) if lines[index].strip() == "---"),
                    None,
                )
                if close_index is None:
                    raise ValueError(f"unterminated YAML frontmatter in {source_path}")
                if existing_title:
                    title_line = next(
                        index for index in range(1, close_index)
                        if FRONTMATTER_TITLE.match(lines[index].rstrip("\r\n"))
                    )
                    newline = "\r\n" if lines[title_line].endswith("\r\n") else "\n" if lines[title_line].endswith("\n") else ""
                    lines[title_line] = f"title: {generated_title}{newline}"
                else:
                    lines.insert(close_index, f"title: {generated_title}\n")
                content = "".join(lines)
            else:
                content = f"---\ntitle: {generated_title}\n---\n{content}"

    lines = content.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return content
    closing = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if closing is None:
        raise ValueError(f"unterminated YAML frontmatter in {source_path}")

    prefix = path_prefix.strip("/")
    in_related = False
    changed = False
    for index in range(1, closing):
        line = lines[index]
        body = line.rstrip("\r\n")
        top_level = re.match(r"^([A-Za-z0-9_-]+):(?:\s|$)", body)
        if top_level:
            in_related = top_level.group(1) == "related"
            if in_related and "[[" in body:
                raise ValueError(f"inline Obsidian links in related frontmatter are unsupported: {source_path}")
            continue
        if not in_related or "[[" not in body:
            continue
        match = RELATED_LIST_LINK.fullmatch(line)
        if not match:
            raise ValueError(f"unsupported related frontmatter link syntax in {source_path}")
        target_raw, separator, _display = match.group("target").partition("|")
        target = target_path(target_raw)
        if prefix and target != prefix and not target.startswith(f"{prefix}/"):
            target = posixpath.join(prefix, target)
        target_without_extension = target[:-3] if target.endswith(".md") else target
        relative = posixpath.relpath(target_without_extension, posixpath.dirname(source_path) or ".")
        encoded = quote(relative, safe="/-._~")
        newline = match.group("newline") or ""
        lines[index] = f'{match.group("prefix")}"{encoded}"{newline}'
        changed = True

    return "".join(lines) if changed else content


def save_snapshot(root: Path, records: list[dict[str, Any]]) -> None:
    for record in records:
        relative = PurePosixPath(record["source_path"])
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
            raise ValueError(f"unsafe exported path: {record['source_path']!r}")
        destination = root.joinpath(*relative.parts)
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(record["content"].encode("utf-8"))


def check_plan_matches(plan: dict[str, Any], current: dict[str, Any], manifest: Path) -> None:
    if plan.get("format") != PLAN_FORMAT:
        raise ValueError(f"plan format must be {PLAN_FORMAT!r}")
    if plan.get("vault_root") != current["vault_root"]:
        raise ValueError("vault root differs from the reviewed plan")
    if plan.get("manifest") != str(manifest.resolve(strict=True)):
        raise ValueError("manifest path differs from the reviewed plan")
    for field in ("count", "total_bytes", "batches", "records"):
        if plan.get(field) != current.get(field):
            raise ValueError(f"source {field} differs from the reviewed plan")


def preflight_workspace(
    endpoint: str,
    workspace: str,
    paths: list[str],
    projection_path: str | None,
    context_template: Path | None,
    records: list[dict[str, Any]],
    path_prefix: str = "",
    resume_existing: bool = False,
    refresh_projection: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    client = FolioMcpClient(endpoint)
    client.initialize()
    client.read_start_here()
    workspaces = client.call_tool("list_workspaces", {}).get("workspaces", [])
    match = next((item for item in workspaces if item.get("iri") == workspace), None)
    if match is None:
        raise FolioMcpError(f"workspace IRI is not registered: {workspace}")
    client.call_tool("select_workspace", {"workspace": workspace})
    guidance = read_optional_file(client, "AGENTS.md")
    sem_text = client.call_tool("read_file", {"path": "sem.json"}).get("content", "")
    try:
        sem_package = json.loads(sem_text)
    except json.JSONDecodeError as error:
        raise FolioMcpError("selected workspace sem.json is not valid JSON") from error
    if not isinstance(sem_package, dict):
        raise FolioMcpError("selected workspace sem.json is not a JSON object")
    base_iri = sem_package.get("baseIRI")
    parsed_base = urlparse(base_iri) if isinstance(base_iri, str) else None
    if not parsed_base or parsed_base.scheme not in {"http", "https"} or not parsed_base.netloc:
        raise FolioMcpError("selected workspace sem.json has no valid HTTP(S) baseIRI")
    drift = client.call_tool("list_drifted_ids", {}).get("documents", [])
    if drift:
        raise FolioMcpError("candidate has drifted document IDs. Resolve them in Folio before import")

    workspace_paths = [f"{PurePosixPath(p)}" for p in paths]
    if len(workspace_paths) != len(set(workspace_paths)):
        raise ValueError("path prefix caused duplicate workspace paths")
    collisions: list[str] = []
    mismatches: list[str] = []
    expected_by_path = {
        path: normalize_folio_header_links(
            record["content"], path, path_prefix=path_prefix
        )
        for path, record in zip(workspace_paths, records)
    }
    for path in workspace_paths:
        existing = read_optional_file(client, path)
        if existing is None:
            continue
        if not resume_existing:
            collisions.append(path)
            continue
        if len(existing.encode("utf-8")) > 1 * 1024 * 1024:
            mismatches.append(path)
            continue
        if without_generated_id(existing, path) != expected_by_path[path]:
            mismatches.append(path)
    existing_projection = read_optional_file(client, projection_path) if projection_path else None
    if existing_projection is not None:
        if not refresh_projection:
            collisions.append(projection_path)
        elif not PROJECTION_RECORD.search(existing_projection):
            raise FolioMcpError(
                f"existing projection path is not a generated wikilink projection: {projection_path}"
            )
    elif refresh_projection and projection_path:
        raise FolioMcpError(f"cannot refresh missing projection: {projection_path}")
    if mismatches:
        raise FolioMcpError("existing candidate notes differ from the normalized reviewed snapshot: " + ", ".join(mismatches[:20]))
    if collisions:
        raise FolioMcpError("candidate already contains target paths: " + ", ".join(collisions[:20]))

    context = read_optional_file(client, "context.jsonld")
    context_report: dict[str, Any] = {"present": context is not None, "created": False}
    if context is None and context_template is not None:
        template_text = context_template.read_text(encoding="utf-8")
        json.loads(template_text)
        result = client.call_tool("create_file", {"path": "context.jsonld", "content": template_text})
        validation = result.get("validation", {})
        if result.get("status") != "committed" or validation.get("new_total", 0) > 0:
            raise FolioMcpError(f"context.jsonld did not commit cleanly: {validation}")
        if client.call_tool("read_file", {"path": "context.jsonld"}).get("content") != template_text:
            raise FolioMcpError("context.jsonld readback does not match the reviewed template")
        context_report = {"present": True, "created": True, "validation": validation}
    elif context is None and any(FRONTMATTER.match(record["content"]) for record in records):
        raise FolioMcpError("notes contain YAML frontmatter but candidate has no context.jsonld; provide --context-template")

    return {
        "workspace": match,
        "baseIRI": base_iri,
        "guidance_present": guidance is not None,
        "existing_projection": existing_projection,
    }, context_report


def execute_load(
    endpoint: str,
    workspace: str,
    bundles: list[dict[str, Any]],
    path_prefix: str,
    projection_path: str | None,
    context_template: Path | None,
    allow_over_read_limit: bool,
    resume_existing: bool,
    refresh_projection: bool,
    result: dict[str, Any],
) -> dict[str, Any]:
    records = [record for bundle in bundles for record in bundle["records"]]
    source_paths = [record["source_path"] for record in records]
    normalized_projection = validate_workspace_path(projection_path, ".ttl") if projection_path else None
    prefixed_paths = [f"{path_prefix.strip('/')}/{p}" if path_prefix.strip("/") else p for p in source_paths]
    for path in prefixed_paths:
        validate_workspace_path(path, ".md")
    result.update({
        "format": "folio-bulk-load-report.v1",
        "workspace": workspace,
        "requested": len(records),
        "batches": [],
        "context": None,
        "verification": [],
        "inventory_count": 0,
        "identity_map_count": 0,
        "projection": None,
        "content_readback_complete": True,
        "ok": False,
        "step": "workspace-preflight",
    })
    workspace_info, context_report = preflight_workspace(
        endpoint, workspace, prefixed_paths, normalized_projection, context_template, records,
        path_prefix=path_prefix,
        resume_existing=resume_existing,
        refresh_projection=refresh_projection,
    )
    result["context"] = context_report
    result["workspace_name"] = workspace_info["workspace"].get("name")
    result["baseIRI"] = workspace_info["baseIRI"]
    result["workspace_guidance_present"] = workspace_info["guidance_present"]
    result["step"] = "imports"
    with tempfile.TemporaryDirectory(prefix="folio-bulk-load-") as temporary:
        temp_root = Path(temporary)
        combined_root = temp_root / "combined"
        combined_root.mkdir(mode=0o700)
        inventory_notes: list[dict[str, str]] = []
        for index, bundle in enumerate(bundles, start=1):
            batch_root = temp_root / f"batch-{index}"
            batch_root.mkdir(mode=0o700)
            save_snapshot(combined_root, bundle["records"])
            normalized_records = []
            prefix = path_prefix.strip("/")
            for record in bundle["records"]:
                workspace_path = f"{prefix}/{record['source_path']}" if prefix else record["source_path"]
                normalized_records.append({
                    **record,
                    "content": normalize_folio_header_links(record["content"], workspace_path, prefix),
                })
            save_snapshot(batch_root, normalized_records)
            batch_notes = notes_with_prefix(normalized_records, path_prefix)
            import_result = import_snapshot(
                FolioMcpClient(endpoint), workspace, batch_notes,
                mode="resume" if resume_existing else "create",
            )
            result["batches"].append({
                "index": index,
                "requested": import_result["requested"],
                "created": import_result["created"],
                "verified_existing": import_result.get("verified_existing", 0),
                "failed": import_result["failed"],
                "outcome_unknown": import_result["outcome_unknown"],
                "not_attempted": import_result["not_attempted"],
                "committed_with_findings": import_result["committed_with_findings"],
                "ok": import_result["ok"],
                "results": import_result["results"],
            })
            if not import_result["ok"]:
                raise FolioMcpError(f"import batch {index} did not complete cleanly: {import_result}")
            result["step"] = "snapshot-verification"
            verification = verify_snapshot(FolioMcpClient(endpoint), workspace, batch_root, path_prefix)
            result["verification"].append(verification)
            if verification.get("mismatches"):
                raise FolioMcpError(f"snapshot verification failed for batch {index}: {verification}")
            if verification.get("over_folio_read_limit"):
                result["content_readback_complete"] = False
                if not allow_over_read_limit:
                    raise FolioMcpError(
                        "some notes exceed Folio's 1 MiB read limit. Review the plan and rerun with "
                        "--allow-over-read-limit only after accepting the readback limitation"
                    )
            inventory_notes.extend(load_notes(batch_root, path_prefix))

        result["step"] = "inventory"
        inventory = collect_inventory(FolioMcpClient(endpoint), workspace, inventory_notes)
        result["inventory_count"] = inventory["count"]
        inventory_by_path = {
            resource["path"]: resource["iri"]
            for resource in inventory["resources"]
        }
        identity_map = build_identity_map(combined_root, inventory_by_path, path_prefix)
        result["identity_map_count"] = len(identity_map)
        result["baseIRI"] = inventory["baseIRI"]
        if len(identity_map) != len(records):
            raise FolioMcpError("identity map does not cover every imported note")

        if normalized_projection:
            result["step"] = "wikilink-projection"
            projection = generate_projection(combined_root, inventory["baseIRI"], path_prefix, identity_map)
            projection_records = len(PROJECTION_RECORD.findall(projection))
            client = FolioMcpClient(endpoint)
            client.initialize()
            client.read_start_here()
            client.call_tool("list_workspaces", {})
            client.call_tool("select_workspace", {"workspace": workspace})
            operation = "write_file" if refresh_projection else "create_file"
            if refresh_projection:
                current = read_optional_file(client, normalized_projection)
                if current != workspace_info["existing_projection"]:
                    raise FolioMcpError("existing projection changed after workspace preflight; refusing replacement")
            written = client.call_tool(operation, {"path": normalized_projection, "content": projection})
            validation = written.get("validation", {})
            if written.get("status") != "committed" or validation.get("new_total", 0) > 0:
                raise FolioMcpError(f"wikilink projection did not commit cleanly: {validation}")
            if client.call_tool("read_file", {"path": normalized_projection}).get("content") != projection:
                raise FolioMcpError("wikilink projection readback mismatch")
            query = f'''PREFIX linkproj: <{inventory["baseIRI"].rstrip('/')}/vocab/link-projection#>
SELECT DISTINCT ?record ?source ?target ?status WHERE {{
  ?record a linkproj:ObsidianWikiLinkProjection ;
          linkproj:sourceDocument ?source ;
          linkproj:targetDocument ?target ;
          linkproj:resolutionStatus ?status .
}}'''
            graph = client.call_tool("query_sparql", {"query": query})
            observed = len(graph.get("bindings", []))
            if observed != projection_records:
                raise FolioMcpError(f"projection SPARQL count mismatch: generated={projection_records}, observed={observed}")
            result["projection"] = {
                "path": normalized_projection,
                "operation": operation,
                "records": projection_records,
                "resolved": projection.count('linkproj:resolutionStatus "resolved"'),
                "unresolved": projection.count('linkproj:resolutionStatus "unresolved"'),
                "validation": validation,
                "sparql_records": observed,
            }

    result["step"] = "final-health-check"
    final_client = FolioMcpClient(endpoint)
    final_client.initialize()
    final_client.read_start_here()
    final_client.call_tool("list_workspaces", {})
    final_client.call_tool("select_workspace", {"workspace": workspace})
    drift = final_client.call_tool("list_drifted_ids", {}).get("documents", [])
    if drift:
        raise FolioMcpError(f"candidate has ID drift after import: {drift}")
    result["drifted_ids"] = 0
    validation = final_client.call_tool("workspace_violations", {"scope": "workspaceOnly"})
    findings = [item for group in validation.get("documents", {}).values() for item in group]
    by_severity: dict[str, int] = {}
    for finding in findings:
        severity = str(finding.get("severity", "unknown"))
        by_severity[severity] = by_severity.get(severity, 0) + 1
    result["workspace_validation"] = {
        "conforms": validation.get("conforms"),
        "finding_count": len(findings),
        "by_severity": by_severity,
    }
    non_info = [finding for finding in findings if finding.get("severity") != "info"]
    if validation.get("conforms") is not True or non_info:
        raise FolioMcpError(f"workspace validation found warning or violation findings: {non_info}")
    result["step"] = "complete"
    result["ok"] = True
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True, help="one approved vault-relative .md path per line")
    parser.add_argument("--plan", type=Path, required=True, help="new plan path for review, or the reviewed plan in execute mode")
    parser.add_argument("--endpoint", help="Folio MCP endpoint, required with --execute")
    parser.add_argument("--workspace-iri", help="registered candidate workspace IRI, required with --execute")
    parser.add_argument("--context-template", type=Path, help="reviewed JSON-LD header context, created only when the candidate lacks one")
    parser.add_argument("--path-prefix", default="", help="optional workspace folder for the source-relative paths")
    parser.add_argument("--projection-path", default="projection/obsidian-wikilinks.ttl", help="workspace path for the generated wikilink projection")
    parser.add_argument("--no-wikilink-projection", action="store_true", help="import notes and build inventory without a wikilink projection")
    parser.add_argument("--allow-over-read-limit", action="store_true", help="continue when note content exceeds Folio's 1 MiB readback limit; report partial byte verification")
    parser.add_argument("--resume", action="store_true", help="verify matching existing note files and continue with missing files")
    parser.add_argument("--refresh-projection", action="store_true", help="replace the existing generated wikilink projection after verifying its identity")
    parser.add_argument("--execute", action="store_true", help="perform Folio writes after the reviewed plan is supplied")
    parser.add_argument("--report", type=Path, help="optional new JSON report path")
    args = parser.parse_args()
    report: dict[str, Any] = {"ok": False}
    try:
        path_prefix = args.path_prefix.strip("/")
        if path_prefix and any(part in {".", ".."} or part.startswith(".") for part in path_prefix.split("/")):
            raise ValueError("unsafe workspace path prefix")
        current_plan, bundles = plan_export(args.vault_root, args.manifest)
        vault_root = Path(current_plan["vault_root"])
        if args.plan.expanduser().resolve(strict=False).is_relative_to(vault_root):
            raise ValueError("plan file must be outside the source vault")
        if args.report and args.report.expanduser().resolve(strict=False).is_relative_to(vault_root):
            raise ValueError("report file must be outside the source vault")
        if args.report and args.report.expanduser().exists():
            raise ValueError("report path already exists; choose a new path")
        report = {"format": PLAN_FORMAT, **current_plan, "ok": True}
        if not args.execute:
            if args.plan.exists():
                raise ValueError("plan path already exists; choose a new path")
            write_json_new(args.plan, current_plan)
            report["plan_path"] = str(args.plan.resolve())
            report["mode"] = "plan"
        else:
            if not args.endpoint or not args.workspace_iri:
                raise ValueError("--endpoint and --workspace-iri are required with --execute")
            if args.refresh_projection and args.no_wikilink_projection:
                raise ValueError("--refresh-projection cannot be used with --no-wikilink-projection")
            reviewed_plan = json.loads(args.plan.read_text(encoding="utf-8"))
            check_plan_matches(reviewed_plan, current_plan, args.manifest)
            over_limit = [record["source_path"] for record in current_plan["records"] if record["folio_read_limit_exceeded"]]
            if over_limit and not args.allow_over_read_limit:
                raise ValueError(
                    "plan contains notes above Folio's 1 MiB read limit. Review these paths and rerun with "
                    "--allow-over-read-limit to accept partial byte verification: " + ", ".join(over_limit)
                )
            context_template = args.context_template.expanduser().resolve(strict=True) if args.context_template else None
            report = {
                "format": "folio-bulk-load-report.v1",
                "workspace": args.workspace_iri,
                "requested": current_plan["count"],
                "batches": [],
                "verification": [],
                "projection": None,
                "ok": False,
                "step": "starting",
            }
            execute_report = execute_load(
                args.endpoint,
                args.workspace_iri,
                bundles,
                path_prefix,
                None if args.no_wikilink_projection else args.projection_path,
                context_template,
                args.allow_over_read_limit,
                args.resume,
                args.refresh_projection,
                report,
            )
            report = {**current_plan, **execute_report, "mode": "execute", "plan_path": str(args.plan.resolve())}
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, FolioMcpError) as error:
        report.update({"ok": False, "error": str(error)})
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.report:
            try:
                write_json_new(args.report, report)
            except (OSError, ValueError) as report_error:
                print(f"report write failed: {report_error}", file=sys.stderr)
        return 1
    if args.report:
        write_json_new(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
