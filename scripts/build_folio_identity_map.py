#!/usr/bin/env python3
"""Join snapshot identities to current Folio resource IRIs by workspace path.

The input inventory is a JSON object with a `resources` array collected from
Folio `find_resources` results. Each item must include its current `path` and
the corresponding `iri`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__:
    from .project_wikilinks import identity_key, read_identifier, validate_identity_map
else:
    from project_wikilinks import identity_key, read_identifier, validate_identity_map


def load_folio_inventory(path: Path) -> dict[str, str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("resources"), list):
        raise ValueError("Folio inventory must be a JSON object with a 'resources' array")

    resources: dict[str, str] = {}
    for row_number, resource in enumerate(payload["resources"], start=1):
        if not isinstance(resource, dict):
            raise ValueError(f"Folio inventory row {row_number} is not a resource object")
        path_value = resource.get("path")
        iri = resource.get("iri")
        if path_value is None:
            continue
        if not isinstance(path_value, str) or not path_value.strip():
            raise ValueError(f"Folio inventory row {row_number} has an invalid path")
        if not isinstance(iri, str):
            raise ValueError(f"Folio inventory row {row_number} has an invalid IRI")
        try:
            validate_identity_map({"inventory-entry": iri})
        except ValueError as error:
            raise ValueError(f"Folio inventory row {row_number} has an invalid IRI") from error
        workspace_path = path_value.strip().lstrip("/")
        prior = resources.get(workspace_path)
        if prior is not None and prior != iri:
            raise ValueError(f"Folio inventory maps one path to multiple IRIs: {workspace_path}")
        resources[workspace_path] = iri
    if not resources:
        raise ValueError("Folio inventory contains no resources with paths")
    return resources


def build_identity_map(source_root: Path, inventory: dict[str, str], path_prefix: str = "") -> dict[str, str]:
    root = source_root.resolve(strict=True)
    prefix = path_prefix.strip("/")
    if prefix and any(part in {".", ".."} for part in prefix.split("/")):
        raise ValueError(f"unsafe snapshot path prefix: {path_prefix!r}")

    identity_map: dict[str, str] = {}
    missing_paths: list[str] = []
    markdown_files = sorted(root.rglob("*.md"), key=lambda path: path.relative_to(root).as_posix())
    for path in markdown_files:
        if path.is_symlink():
            raise ValueError(f"symlink in snapshot: {path}")
        relative = path.relative_to(root).as_posix()
        workspace_path = f"{prefix}/{relative}" if prefix else relative
        content = path.read_bytes().decode("utf-8")
        identifier_field, identifier = read_identifier(content, workspace_path)
        key = identity_key(identifier_field, identifier)
        if key in identity_map:
            raise ValueError(f"duplicate stable identity in snapshot: {key!r}")
        iri = inventory.get(workspace_path)
        if iri is None:
            missing_paths.append(workspace_path)
            continue
        identity_map[key] = iri

    if missing_paths:
        details = "\n  ".join(missing_paths)
        raise ValueError(
            "Folio inventory has no resource at these snapshot paths. "
            "Confirm the workspace, snapshot, and path prefix, then refresh the find_resources inventory:\n  "
            f"{details}"
        )
    if not identity_map:
        raise ValueError("snapshot contains no Markdown files")
    return dict(sorted(validate_identity_map(identity_map).items()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True, help="root of the Markdown snapshot")
    parser.add_argument("--path-prefix", default="", help="workspace path containing the snapshot")
    parser.add_argument(
        "--folio-inventory",
        type=Path,
        required=True,
        help="JSON file containing collected find_resources results",
    )
    args = parser.parse_args()
    try:
        inventory = load_folio_inventory(args.folio_inventory)
        identity_map = build_identity_map(args.source_root, inventory, args.path_prefix)
        sys.stdout.write(json.dumps(identity_map, ensure_ascii=False, indent=2) + "\n")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
        print(f"build_folio_identity_map: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
