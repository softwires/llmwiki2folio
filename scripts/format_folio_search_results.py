#!/usr/bin/env python3
"""Deduplicate Folio search hits and separate content from guidance results.

This formatter does not call Folio or change its ranking. It preserves the
first occurrence of each path and groups results into wiki, inbox, other,
guidance, and pathless lanes.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def is_guidance_path(path: str) -> bool:
    """Return whether a workspace-relative Markdown path is agent guidance."""
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized == "AGENTS.md" or normalized.startswith(".claude/skills/")


def format_search_results(response: Mapping[str, Any]) -> dict[str, Any]:
    """Deduplicate a Folio search response and return ordered result lanes.

    Markdown results are deduplicated by their workspace-relative ``path``.
    The first hit for a path is retained, preserving Folio's ranking order.
    Results without a usable path are retained in the separate ``pathless``
    lane because they cannot be safely deduplicated as files.
    """
    raw_hits = response.get("hits", [])
    if not isinstance(raw_hits, list):
        raise ValueError("Folio search response 'hits' must be a list")

    lanes: dict[str, list[dict[str, Any]]] = {
        "wiki": [],
        "inbox": [],
        "other": [],
        "guidance": [],
        "pathless": [],
    }
    seen_paths: set[str] = set()

    for position, raw_hit in enumerate(raw_hits, start=1):
        if not isinstance(raw_hit, Mapping):
            raise ValueError(f"Folio search hit {position} must be an object")
        hit = dict(raw_hit)
        raw_path = hit.get("path")
        path = raw_path.strip().replace("\\", "/") if isinstance(raw_path, str) else ""
        while path.startswith("./"):
            path = path[2:]
        formatted_hit = {**hit, "folio_rank": position}

        if not path:
            lanes["pathless"].append(formatted_hit)
            continue
        if path in seen_paths:
            continue
        seen_paths.add(path)

        if is_guidance_path(path):
            lane = "guidance"
        elif path.startswith("wiki/"):
            lane = "wiki"
        elif path.startswith("inbox/"):
            lane = "inbox"
        else:
            lane = "other"
        lanes[lane].append(formatted_hit)

    return {"mode": response.get("mode"), **lanes}


def read_json(path: str | None) -> Any:
    if path is None or path == "-":
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input",
        nargs="?",
        help="JSON file containing one Folio search response, or - for stdin",
    )
    args = parser.parse_args(argv)
    response = read_json(args.input)
    if not isinstance(response, Mapping):
        parser.error("input JSON must be an object containing a Folio search response")
    try:
        formatted = format_search_results(response)
    except ValueError as error:
        parser.error(str(error))
    json.dump(formatted, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
