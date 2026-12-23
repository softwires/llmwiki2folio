#!/usr/bin/env python3
"""Build a deterministic Turtle projection from path-style Obsidian wikilinks.

This bounded pilot supports links of the form [[wiki/path]] and
[[wiki/path|display text]]. It does not interpret aliases, headings, blocks,
or basename-only resolution. Unsupported or escaping target paths fail closed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import re
import sys
from pathlib import Path
from typing import Mapping
from urllib.parse import quote


WIKILINK = re.compile(r"(?<!\\)\[\[([^\]\r\n]+)\]\]")
IDENTIFIER = re.compile(r"(?m)^(address|id):\s*[\"']?([^\"'\r\n#]+?)[\"']?\s*(?:#.*)?$")
IRI_VALUE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"{}|^`\\]*$")

PREFIXES = """@prefix dct: <http://purl.org/dc/terms/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix linkproj: <{base}/vocab/link-projection#> .

linkproj:ObsidianWikiLinkProjection a rdfs:Class .
linkproj:UnresolvedWikiTarget a rdfs:Class .
dct:references a rdf:Property .
prov:wasDerivedFrom a rdf:Property .
linkproj:sourceDocument a rdf:Property .
linkproj:targetDocument a rdf:Property .
linkproj:rawText a rdf:Property .
linkproj:targetPath a rdf:Property .
linkproj:targetAddress a rdf:Property .
linkproj:targetIdentifier a rdf:Property .
linkproj:displayText a rdf:Property .
linkproj:sourcePath a rdf:Property .
linkproj:sourceAddress a rdf:Property .
linkproj:sourceIdentifier a rdf:Property .
linkproj:sourceSHA256 a rdf:Property .
linkproj:sourceLine a rdf:Property .
linkproj:resolutionStatus a rdf:Property .
"""


def turtle_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def document_iri(base_iri: str, relative_path: str) -> str:
    without_extension = relative_path[:-3] if relative_path.endswith(".md") else relative_path
    return f"{base_iri.rstrip('/')}/{quote(without_extension, safe='/-._~')}"


def read_identifier(text: str, source_path: str) -> tuple[str, str]:
    match = IDENTIFIER.search(text)
    if not match:
        return "path", source_path
    field, value = match.group(1), match.group(2).strip()
    if not value:
        raise ValueError(f"empty {field} frontmatter in {source_path}")
    return field, value


def identity_key(field: str, value: str) -> str:
    return value if field == "address" else f"{field}:{value}"


def target_path(raw_target: str) -> str:
    target = raw_target.strip()
    if not target:
        raise ValueError("empty wikilink target")
    if "#" in target or "^" in target:
        raise ValueError(f"heading and block wikilinks are outside this pilot: {raw_target!r}")
    if not target or target.startswith("/") or "\\" in target:
        raise ValueError(f"unsupported or absolute wikilink target: {raw_target!r}")
    normalized = posixpath.normpath(target)
    if normalized == ".." or normalized.startswith("../"):
        raise ValueError(f"wikilink escapes the snapshot: {raw_target!r}")
    if not normalized.endswith(".md"):
        normalized += ".md"
    return normalized


def load_identity_map(path: Path) -> dict[str, str]:
    def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate address in identity map: {key!r}")
            result[key] = value
        return result

    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid identity map JSON: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("identity map must be a JSON object of stable-identity-to-IRI entries")
    return validate_identity_map(data)


def validate_identity_map(data: Mapping[str, object]) -> dict[str, str]:
    identity_map: dict[str, str] = {}
    seen_iris: set[str] = set()
    for identity, iri in data.items():
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("identity map keys must be non-empty strings")
        if not isinstance(iri, str) or not IRI_VALUE.fullmatch(iri):
            raise ValueError(f"identity map entry for {identity!r} must contain an absolute IRI")
        if iri in seen_iris:
            raise ValueError(f"identity map assigns the same IRI more than once: {iri}")
        identity_map[identity] = iri
        seen_iris.add(iri)
    return identity_map


def generate_projection(
    source_root: Path,
    base_iri: str,
    path_prefix: str = "",
    identity_map: Mapping[str, str] | None = None,
) -> str:
    if identity_map is not None:
        identity_map = validate_identity_map(identity_map)
    root = source_root.resolve(strict=True)
    prefix = path_prefix.strip("/")
    if prefix and any(part in {".", ".."} for part in prefix.split("/")):
        raise ValueError(f"unsafe snapshot path prefix: {path_prefix!r}")
    markdown_files = sorted(root.rglob("*.md"), key=lambda path: path.relative_to(root).as_posix())
    path_set: set[str] = set()
    documents: list[tuple[str, str, str, str, str, str, str]] = []
    identities_seen: set[str] = set()

    for path in markdown_files:
        if path.is_symlink():
            raise ValueError(f"symlink in snapshot: {path}")
        relative = path.relative_to(root).as_posix()
        if prefix:
            relative = f"{prefix}/{relative}"
        content = path.read_bytes()
        text = content.decode("utf-8")
        identifier_field, identifier = read_identifier(text, relative)
        key = identity_key(identifier_field, identifier)
        if key in identities_seen:
            raise ValueError(f"duplicate stable identity in snapshot: {key!r}")
        identities_seen.add(key)
        digest = hashlib.sha256(content).hexdigest()
        path_set.add(relative)
        iri = identity_map.get(key, document_iri(base_iri, relative)) if identity_map is not None else document_iri(base_iri, relative)
        documents.append((relative, text, key, identifier_field, identifier, digest, iri))

    if identity_map is not None:
        missing = sorted(identities_seen - identity_map.keys())
        stale = sorted(identity_map.keys() - identities_seen)
        if missing:
            raise ValueError(f"identity map is missing snapshot identities: {', '.join(missing)}")
        if stale:
            raise ValueError(f"identity map contains identities absent from snapshot: {', '.join(stale)}")

    document_iris = {row[0]: row[6] for row in documents}
    document_identifiers = {row[0]: (row[3], row[4]) for row in documents}

    lines = [PREFIXES.format(base=base_iri.rstrip("/")).rstrip(), ""]
    unresolved: dict[str, str] = {}
    known_iris = set(document_iris.values())
    for source_path, text, key, identifier_field, identifier, digest, source_iri in documents:
        per_source_index = 0
        for match in WIKILINK.finditer(text):
            raw_text = match.group(1)
            target_raw, separator, display = raw_text.partition("|")
            target = target_path(target_raw)
            if not prefix or target == prefix or target.startswith(f"{prefix}/"):
                workspace_target = target
            else:
                workspace_target = f"{prefix}/{target}"
            if workspace_target in document_iris:
                target_iri = document_iris[workspace_target]
            else:
                target_iri = unresolved.get(workspace_target)
                if target_iri is None:
                    target_iri = document_iri(base_iri, workspace_target)
                    if target_iri in known_iris:
                        unresolved_component = quote(workspace_target, safe="-._~")
                        target_iri = f"{base_iri.rstrip('/')}/projection/unresolved-wiki-targets/{unresolved_component}"
                    unresolved[workspace_target] = target_iri
            target_identifier = document_identifiers.get(workspace_target)
            display_text = display.strip() if separator else target_raw.strip()
            line_number = text.count("\n", 0, match.start()) + 1
            per_source_index += 1
            identity_token = identifier if identifier_field == "address" else hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
            record_id = f"link-{identity_token}-{digest[:12]}-{per_source_index}"
            record_iri = f"{base_iri.rstrip('/')}/projection/obsidian-wikilinks#{record_id}"

            lines.extend(
                [
                    f"<{source_iri}> dct:references <{target_iri}> .",
                    f"<{record_iri}> a linkproj:ObsidianWikiLinkProjection ;",
                    f"  linkproj:sourceDocument <{source_iri}> ;",
                    f"  linkproj:targetDocument <{target_iri}> ;",
                    f"  linkproj:rawText {turtle_string(raw_text)} ;",
                    f"  linkproj:targetPath {turtle_string(target)} ;",
                    *(
                        [f"  linkproj:targetAddress {turtle_string(target_identifier[1])} ;"]
                        if target_identifier and target_identifier[0] == "address"
                        else [f"  linkproj:targetIdentifier {turtle_string(f'{target_identifier[0]}:{target_identifier[1]}')} ;"]
                        if target_identifier
                        else []
                    ),
                    f"  linkproj:displayText {turtle_string(display_text)} ;",
                    f"  linkproj:sourcePath {turtle_string(source_path)} ;",
                    *(
                        [f"  linkproj:sourceAddress {turtle_string(identifier)} ;"]
                        if identifier_field == "address"
                        else [f"  linkproj:sourceIdentifier {turtle_string(f'{identifier_field}:{identifier}')} ;"]
                    ),
                    f"  linkproj:sourceSHA256 {turtle_string(digest)} ;",
                    f"  linkproj:sourceLine \"{line_number}\"^^xsd:integer ;",
                    f"  linkproj:resolutionStatus {turtle_string('resolved' if workspace_target in path_set else 'unresolved')} ;",
                    f"  prov:wasDerivedFrom <{source_iri}> .",
                ]
            )

    for target in sorted(unresolved):
        target_iri = unresolved[target]
        lines.append(f"<{target_iri}> a linkproj:UnresolvedWikiTarget .")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True, help="root of a Markdown snapshot")
    parser.add_argument("--base-iri", required=True, help="workspace base IRI")
    parser.add_argument("--path-prefix", default="", help="path in the workspace that contains this snapshot")
    parser.add_argument(
        "--identity-map",
        type=Path,
        help="JSON object mapping every snapshot identity to its current Folio resource IRI",
    )
    args = parser.parse_args()
    try:
        identity_map = load_identity_map(args.identity_map) if args.identity_map else None
        sys.stdout.write(generate_projection(args.source_root, args.base_iri, args.path_prefix, identity_map))
    except (OSError, UnicodeError, ValueError) as error:
        print(f"project_wikilinks: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
