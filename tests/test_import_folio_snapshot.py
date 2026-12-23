from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.folio_mcp_client import FolioMcpError
from scripts.import_folio_snapshot import existing_snapshot_paths, load_snapshot, path_identifier


class FakeFolioClient:
    def __init__(self, files: dict[str, str], iris: dict[str, str]) -> None:
        self.files = files
        self.iris = iris

    def call_tool(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        if name == "glob_files":
            return {
                "matches": [
                    {"path": path, "type": "file"}
                    for path in self.files
                ],
                "truncated": False,
            }
        if name == "read_file":
            path = str(arguments["path"])
            return {"content": self.files[path]}
        if name == "find_resources":
            return {
                "resources": [
                    {"path": path, "iri": iri, "type": "MarkdownDocument"}
                    for path, iri in self.iris.items()
                ]
            }
        raise AssertionError(f"unexpected Folio call: {name}")


class ImportSnapshotTests(unittest.TestCase):
    def test_path_identifier_uses_the_same_path_identity_as_folio(self) -> None:
        self.assertEqual(path_identifier("wiki/hot.md"), ("id", "/wiki/hot"))

    def test_refresh_accepts_folio_path_id_when_source_has_no_identifier(self) -> None:
        client = FakeFolioClient(
            {"wiki/hot.md": "---\nid: /wiki/hot\n---\n# Old\n"},
            {"wiki/hot.md": "https://example.test/base/wiki/hot"},
        )
        notes = [{"path": "wiki/hot.md", "content": "---\ntitle: Hot\n---\n# New\n"}]
        self.assertEqual(
            existing_snapshot_paths(client, notes, "https://example.test/base/"),
            {"wiki/hot.md": "https://example.test/base/wiki/hot"},
        )

    def test_refresh_accepts_a_missing_path_id_when_the_resource_iri_matches(self) -> None:
        client = FakeFolioClient(
            {"wiki/hot.md": "---\ntitle: Hot\n---\n# Old\n"},
            {"wiki/hot.md": "https://example.test/base/wiki/hot"},
        )
        notes = [{"path": "wiki/hot.md", "content": "---\ntitle: Hot\n---\n# New\n"}]
        self.assertEqual(
            existing_snapshot_paths(client, notes, "https://example.test/base/"),
            {"wiki/hot.md": "https://example.test/base/wiki/hot"},
        )

    def test_refresh_rejects_a_path_id_that_does_not_match_the_target_path(self) -> None:
        client = FakeFolioClient(
            {"wiki/hot.md": "---\nid: /wiki/other\n---\n# Old\n"},
            {"wiki/hot.md": "https://example.test/base/wiki/hot"},
        )
        notes = [{"path": "wiki/hot.md", "content": "---\ntitle: Hot\n---\n# New\n"}]
        with self.assertRaisesRegex(FolioMcpError, "path identity mismatch"):
            existing_snapshot_paths(client, notes, "https://example.test/base/")

    def test_refresh_rejects_a_path_id_with_a_different_resource_iri(self) -> None:
        client = FakeFolioClient(
            {"wiki/hot.md": "---\nid: /wiki/hot\n---\n# Old\n"},
            {"wiki/hot.md": "https://example.test/other/wiki/hot"},
        )
        notes = [{"path": "wiki/hot.md", "content": "---\ntitle: Hot\n---\n# New\n"}]
        with self.assertRaisesRegex(FolioMcpError, "path identity mismatch"):
            existing_snapshot_paths(client, notes, "https://example.test/base/")

    def test_import_stays_limited_to_ten_notes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for index in range(11):
                (root / f"note-{index:02}.md").write_text(
                    f"---\naddress: note-{index:02}\n---\n# Note {index}\n",
                    encoding="utf-8",
                )
            with self.assertRaisesRegex(ValueError, "above the 10-note import limit"):
                load_snapshot(root, "")

    def test_loads_an_inbox_only_snapshot_with_exact_workspace_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            inbox = root / "inbox" / "ShortCut-AI-Summaries"
            inbox.mkdir(parents=True)
            path = inbox / "example.md"
            content = "---\naddress: source-001\n---\n# Example\n"
            path.write_text(content, encoding="utf-8")
            self.assertEqual(load_snapshot(root, ""), [{"path": "inbox/ShortCut-AI-Summaries/example.md", "content": content}])


if __name__ == "__main__":
    unittest.main()
