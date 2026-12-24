#!/usr/bin/env python3
"""Expand a validated candidate-export JSON bundle into a private temp snapshot.

This helper writes only under the system temporary directory. It does not
access the source vault or mutate a Folio workspace. Every path, size, and
source hash is checked before the snapshot is created.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any


EXPECTED_FORMAT = "folio-candidate-export.v1"
TEMP_ROOT = Path(tempfile.gettempdir()).resolve()
MAX_FILES = 10
MAX_BYTES = 2 * 1024 * 1024


def load_bundle(path: Path) -> tuple[list[tuple[PurePosixPath, bytes, str]], int]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("format") != EXPECTED_FORMAT:
        raise ValueError(f"bundle format must be {EXPECTED_FORMAT!r}")
    records = value.get("records")
    if not isinstance(records, list) or not records or len(records) > MAX_FILES:
        raise ValueError(f"bundle must contain between 1 and {MAX_FILES} records")
    if value.get("count") != len(records):
        raise ValueError("bundle count does not match its records")

    materialized: list[tuple[PurePosixPath, bytes, str]] = []
    seen_paths: set[str] = set()
    total_bytes = 0
    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise ValueError(f"bundle record {index} is not an object")
        source_path = record.get("source_path")
        content = record.get("content")
        expected_hash = record.get("sha256")
        if not isinstance(source_path, str) or "\\" in source_path:
            raise ValueError(f"bundle record {index} has an invalid source_path")
        relative = PurePosixPath(source_path)
        if (
            relative.is_absolute()
            or any(part in {"", ".", ".."} for part in relative.parts)
            or not relative.parts
            or relative.parts[0] not in {"wiki", "inbox"}
            or relative.suffix.lower() != ".md"
        ):
            raise ValueError(f"bundle record {index} has an unsafe Markdown path: {source_path!r}")
        normalized = relative.as_posix()
        if normalized in seen_paths:
            raise ValueError(f"bundle contains a duplicate path: {normalized}")
        seen_paths.add(normalized)
        if not isinstance(content, str):
            raise ValueError(f"bundle record {index} has no UTF-8 content")
        content_bytes = content.encode("utf-8")
        actual_hash = hashlib.sha256(content_bytes).hexdigest()
        if expected_hash != actual_hash:
            raise ValueError(f"bundle record {index} source hash does not match: {normalized}")
        if record.get("size_bytes") != len(content_bytes):
            raise ValueError(f"bundle record {index} size does not match: {normalized}")
        total_bytes += len(content_bytes)
        if total_bytes > MAX_BYTES:
            raise ValueError(f"bundle exceeds the {MAX_BYTES}-byte limit")
        materialized.append((relative, content_bytes, actual_hash))
    if value.get("total_bytes") != total_bytes:
        raise ValueError("bundle total_bytes does not match its records")
    return materialized, total_bytes


def materialize(bundle_path: Path, output_root: Path) -> dict[str, Any]:
    bundle_path = bundle_path.resolve(strict=True)
    if not bundle_path.is_file():
        raise ValueError("bundle must be a regular file")
    if output_root.exists() or output_root.is_symlink():
        raise ValueError("output directory already exists")
    output_root = output_root.resolve(strict=False)
    if output_root == TEMP_ROOT or not output_root.is_relative_to(TEMP_ROOT):
        raise ValueError(f"output directory must be a new path under {TEMP_ROOT}")
    files, total_bytes = load_bundle(bundle_path)
    output_root.mkdir(mode=0o700)
    try:
        for relative, content, _ in files:
            destination = output_root.joinpath(*relative.parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
    except Exception:
        shutil.rmtree(output_root, ignore_errors=True)
        raise
    return {
        "output": str(output_root),
        "count": len(files),
        "total_bytes": total_bytes,
        "records": [
            {"source_path": path.as_posix(), "size_bytes": len(content), "sha256": sha256}
            for path, content, sha256 in files
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True, help="candidate-export JSON bundle")
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="new snapshot directory under the system temporary directory",
    )
    args = parser.parse_args()
    try:
        result = materialize(args.bundle, args.output)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"materialize_export_bundle: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
