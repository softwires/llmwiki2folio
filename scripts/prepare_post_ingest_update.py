#!/usr/bin/env python3
"""Prepare private Folio update manifests from a completed wiki-ingest result.

This command reads only the successful transaction result and an existing,
reviewed complete-scope manifest. It never scans or reads the source vault.
It writes a proposed delta split into Folio's supported batch size so a person
can review the exact paths before exporting any note bodies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any


RESULT_SCHEMA = "claude-obsidian.transaction-result.v1"
MAX_BATCH_FILES = 10
SAFE_PATH = re.compile(r"^(?:wiki|inbox)/(?!/)[^\\\x00]+\.md$")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return value


def parse_paths(path: Path) -> list[str]:
    result: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.removeprefix("- ").removeprefix("* ").strip().strip("`")
        if not SAFE_PATH.fullmatch(line):
            raise ValueError(f"unsupported or unsafe manifest path: {line}")
        if any(part in {"", ".", ".."} or part.startswith(".") for part in line.split("/")):
            raise ValueError(f"unsupported or unsafe manifest path: {line}")
        result.append(line)
    if not result:
        raise ValueError("complete-scope manifest is empty")
    if len(result) != len(set(result)):
        raise ValueError("complete-scope manifest contains duplicate paths")
    return result


def eligible_scope_path(path: str) -> bool:
    return bool(SAFE_PATH.fullmatch(path)) and not any(
        part in {"", ".", ".."} or part.startswith(".") for part in path.split("/")
    )


def completed_ingest_paths(result: dict[str, Any]) -> list[str]:
    if result.get("schema") != RESULT_SCHEMA:
        raise ValueError(f"result schema must be {RESULT_SCHEMA}")
    if result.get("status") != "complete":
        raise ValueError("wiki-ingest result is not complete")
    if result.get("operation_type") != "ingest":
        raise ValueError("result operation_type is not ingest")
    paths = result.get("changed_paths")
    if not isinstance(paths, list) or any(not isinstance(item, str) for item in paths):
        raise ValueError("completed ingest result has no valid changed_paths list")
    if len(paths) != len(set(paths)):
        raise ValueError("completed ingest result contains duplicate changed paths")
    return paths


def prepare(result: dict[str, Any], full_paths: list[str]) -> dict[str, Any]:
    changed = completed_ingest_paths(result)
    full_set = set(full_paths)
    eligible = sorted(path for path in changed if path in full_set)
    proposed_additions = sorted(
        path for path in changed
        if eligible_scope_path(path)
        and path not in full_set
    )
    ignored = sorted(path for path in changed if path not in full_set and path not in proposed_additions)
    batches = [eligible[index : index + MAX_BATCH_FILES] for index in range(0, len(eligible), MAX_BATCH_FILES)]
    return {
        "format": "folio-post-ingest-plan.v1",
        "operation_id": result.get("operation_id"),
        "operation_type": result.get("operation_type"),
        "changed_paths": changed,
        "update_paths": eligible,
        "out_of_scope_markdown_paths": proposed_additions,
        "other_changed_paths": ignored,
        "batch_size": MAX_BATCH_FILES,
        "batches": batches,
        "note": "Review update_paths. Review out_of_scope_markdown_paths before extending the complete-scope manifest. No source note bodies were read.",
    }


def write_private_new(path: Path, content: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ingest-result", type=Path, required=True, help="successful wiki-ingest transaction result JSON")
    parser.add_argument("--full-manifest", type=Path, required=True, help="private complete-scope Markdown path manifest")
    parser.add_argument("--output-dir", type=Path, required=True, help="new private directory outside the source vault and repository")
    parser.add_argument("--vault-root", type=Path, required=True, help="source vault root, used only to prevent output inside it")
    args = parser.parse_args()
    try:
        vault_root = args.vault_root.expanduser().resolve(strict=True)
        if not vault_root.is_dir():
            raise ValueError("source vault root is not a directory")
        output_dir = args.output_dir.expanduser().resolve(strict=False)
        project_root = Path(__file__).resolve().parents[1]
        if output_dir == vault_root or output_dir.is_relative_to(vault_root):
            raise ValueError("output directory must be outside the source vault")
        if output_dir == project_root or output_dir.is_relative_to(project_root):
            raise ValueError("output directory must be outside the project repository")
        if output_dir.exists():
            raise ValueError("output directory must be new")

        result = read_json(args.ingest_result.expanduser())
        full_manifest = args.full_manifest.expanduser()
        full_paths = parse_paths(full_manifest)
        plan = prepare(result, full_paths)
        plan["full_manifest_sha256"] = sha256(full_manifest.read_bytes())
        plan["ingest_result_sha256"] = sha256(args.ingest_result.expanduser().read_bytes())

        output_dir.mkdir(parents=True, mode=0o700)
        for index, batch in enumerate(plan["batches"], start=1):
            name = f"delta-{index:03d}.mdpaths"
            write_private_new(output_dir / name, "\n".join(batch) + "\n")
        report_path = output_dir / "post-ingest-plan.json"
        write_private_new(report_path, json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"post-ingest preparation refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"plan": str(report_path), **plan}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
