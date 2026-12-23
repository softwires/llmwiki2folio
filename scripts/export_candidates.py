#!/usr/bin/env python3
"""Build a hash-checked, one-way bundle for a reviewed Markdown manifest.

Run only through UV. The script reads exactly the Markdown paths in
the supplied manifest and writes a new JSON bundle outside the source vault.
It does not write to the source vault or to Folio.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from .collect_folio_inventory import note_title
except ImportError:
    from collect_folio_inventory import note_title


MAX_FILES = 10
MAX_BYTES = 2 * 1024 * 1024
FOLIO_READ_LIMIT_BYTES = 1 * 1024 * 1024
APPROVED_TABLE_PATH = re.compile(r"`([^`]+\.md)`")
FRONTMATTER_IDENTIFIER = re.compile(r"(?m)^(address|id):\s*([^\s#][^\n]*)\s*$")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def approved_paths(candidate_file: Path, *, max_files: int | None = MAX_FILES) -> list[str]:
    paths: list[str] = []
    for line in candidate_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "<!--")):
            continue
        if stripped.startswith("|"):
            paths.extend(APPROVED_TABLE_PATH.findall(stripped))
            continue
        value = stripped.removeprefix("- ").removeprefix("* ").strip().strip("`")
        if value.lower().endswith(".md"):
            paths.append(value)
    if not paths:
        raise ValueError("Candidate list is empty")
    if len(paths) != len(set(paths)):
        raise ValueError("Candidate list contains duplicate paths")
    if max_files is not None and len(paths) > max_files:
        raise ValueError(f"Candidate list exceeds the {max_files}-file limit")
    return paths


def checked_file(vault: Path, relative: str) -> Path:
    if "\\" in relative:
        raise ValueError(f"Rejected non-POSIX candidate path: {relative}")
    raw_parts = relative.split("/")
    if any(part in {"", ".", ".."} or part.startswith(".") for part in raw_parts):
        raise ValueError(f"Rejected unsafe candidate path: {relative}")
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts or rel.suffix.lower() != ".md" or any(part.startswith(".") for part in rel.parts):
        raise ValueError(f"Rejected unsupported candidate path: {relative}")
    current = vault
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Rejected symlink in candidate path: {relative}")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(vault):
        raise ValueError(f"Candidate resolves outside the vault: {relative}")
    if not resolved.is_file():
        raise ValueError(f"Candidate is not a regular file: {relative}")
    return resolved


def make_bundle_from_paths(vault: Path, paths: list[str]) -> dict[str, object]:
    requested_vault = Path(vault)
    if not requested_vault.is_absolute():
        raise ValueError("Source vault path must be absolute")
    current = Path(requested_vault.anchor)
    for part in requested_vault.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Source vault path contains a symlink: {current}")
    resolved_vault = vault.resolve(strict=True)
    if not resolved_vault.is_dir():
        raise ValueError(f"Source vault is not a directory: {resolved_vault}")
    if not paths or len(paths) > MAX_FILES or len(paths) != len(set(paths)):
        raise ValueError(f"Candidate paths must contain 1 to {MAX_FILES} unique Markdown files")
    records: list[dict[str, object]] = []
    total_bytes = 0

    for relative in paths:
        source = checked_file(resolved_vault, relative)
        before = source.stat()
        if total_bytes + before.st_size > MAX_BYTES:
            raise ValueError(f"Candidate set would exceed the {MAX_BYTES}-byte limit at {relative}")
        before_bytes = source.read_bytes()
        before_hash = sha256(before_bytes)
        after = source.stat()
        after_bytes = source.read_bytes()
        after_hash = sha256(after_bytes)
        if before_hash != after_hash or before_bytes != after_bytes:
            raise RuntimeError(f"Source changed during export read: {relative}")
        if before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size:
            raise RuntimeError(f"Source metadata changed during export read: {relative}")

        text = after_bytes.decode("utf-8")
        header = text.split("\n---", 1)[0] if text.startswith("---\n") else ""
        identifiers = {field: value.strip().strip("\"'") for field, value in FRONTMATTER_IDENTIFIER.findall(header)}
        stable_id_field = "address" if identifiers.get("address") else "id" if identifiers.get("id") else None
        stable_id = identifiers.get(stable_id_field) if stable_id_field else None
        total_bytes += len(after_bytes)
        folio_read_limit_exceeded = len(after_bytes) > FOLIO_READ_LIMIT_BYTES
        records.append(
            {
                "source_path": relative,
                "stable_id": stable_id,
                "stable_id_field": stable_id_field,
                "title": note_title(text, relative),
                "size_bytes": len(after_bytes),
                "folio_read_limit_exceeded": folio_read_limit_exceeded,
                "mtime_ns": after.st_mtime_ns,
                "sha256": after_hash,
                "content": text,
            }
        )

    if total_bytes > MAX_BYTES:
        raise ValueError(f"Candidate set is {total_bytes} bytes, above the {MAX_BYTES}-byte limit")

    return {
        "format": "folio-candidate-export.v1",
        "vault_root": str(resolved_vault),
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "count": len(records),
        "total_bytes": total_bytes,
        "records": records,
    }


def make_bundle(vault: Path, candidates: Path) -> dict[str, object]:
    return make_bundle_from_paths(vault, approved_paths(candidates))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vault", type=Path, required=True, help="root of the selected Markdown vault")
    parser.add_argument("--candidates", type=Path, required=True, help="reviewed Markdown path manifest")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        vault_root = args.vault.expanduser().resolve(strict=True)
        if not vault_root.is_dir():
            raise ValueError("Source vault root must be a directory")
        output = args.output.expanduser().resolve(strict=False)
        if output.is_relative_to(vault_root):
            raise ValueError("Output must be outside the source vault")
        if output.exists():
            raise ValueError("Output must be a new file")
        bundle = make_bundle(vault_root, args.candidates.expanduser())
        payload = json.dumps(bundle, ensure_ascii=False, indent=2) + "\n"
        output.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        print(f"export refused: {exc}", file=sys.stderr)
        return 2

    folio_read_limit_warnings = [
        {"source_path": record["source_path"], "size_bytes": record["size_bytes"]}
        for record in bundle["records"]
        if record["folio_read_limit_exceeded"]
    ]
    summary = {
        "output": str(args.output.resolve()),
        "count": bundle["count"],
        "total_bytes": bundle["total_bytes"],
        "records": [
            {key: record[key] for key in ("source_path", "stable_id", "stable_id_field", "title", "size_bytes", "mtime_ns", "sha256")}
            for record in bundle["records"]
        ],
        "folio_read_limit_warnings": folio_read_limit_warnings,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for warning in folio_read_limit_warnings:
        print(
            "warning: Folio read_file/grep cannot verify full content above 1 MiB "
            f"({warning['size_bytes']} bytes): {warning['source_path']}",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
