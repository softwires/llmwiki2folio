from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from scripts.collect_folio_inventory import (
    FolioMcpClient,
    FolioMcpError,
    collect_inventory,
    load_notes,
)


WORKSPACE = "urn:semvia.fid:test-workspace"
BASE_IRI = "https://example.org/test-package"


class FakeFolioClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.drifted: list[dict[str, str]] = []
        self.resources: dict[str, list[dict[str, str]]] = {}
        self.files: dict[str, str] = {}
        self.registered = True

    def initialize(self) -> None:
        self.calls.append(("initialize", {}))

    def read_start_here(self) -> None:
        self.calls.append(("read_start_here", {}))

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, arguments))
        if name == "list_workspaces":
            workspaces = [{"iri": WORKSPACE}] if self.registered else []
            return {"workspaces": workspaces}
        if name == "select_workspace":
            return {"selected": arguments["workspace"]}
        if name == "read_file":
            path = arguments.get("path")
            if path == "sem.json":
                return {"content": f'{{"baseIRI":"{BASE_IRI}"}}'}
            return {"content": self.files.get(str(path), "")}
        if name == "list_drifted_ids":
            return {"documents": self.drifted}
        if name == "find_resources":
            return {"resources": self.resources.get(arguments["text"], [])}
        raise AssertionError(f"unexpected tool call {name}")


class CollectFolioInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "snapshot"
        self.notes_root = self.root / "wiki"
        self.notes_root.mkdir(parents=True)
        (self.notes_root / "alpha.md").write_text("# Alpha note\n\nText.\n", encoding="utf-8")
        (self.notes_root / "beta.md").write_text("# Beta note\n\nText.\n", encoding="utf-8")
        self.client = FakeFolioClient()
        self.client.resources = {
            "Alpha note": [
                {"label": "Alpha note", "iri": f"{BASE_IRI}/wiki/alpha", "type": "MarkdownDocument", "path": "wiki/alpha.md"}
            ],
            "Beta graph label": [
                {"label": "Beta graph label", "iri": f"{BASE_IRI}/wiki/beta", "type": "MarkdownDocument", "path": "wiki/beta.md"}
            ],
        }
        self.client.files = {
            "wiki/alpha.md": "# Alpha note\n\nText.\n",
            "wiki/beta.md": "# Beta note\n\nText.\n",
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_collects_path_filtered_resources_and_workspace_base_iri(self) -> None:
        notes = load_notes(self.root, "")
        result = collect_inventory(self.client, WORKSPACE, notes, {"wiki/beta.md": "Beta graph label"})

        self.assertEqual(result["baseIRI"], BASE_IRI)
        self.assertEqual(result["workspace"], WORKSPACE)
        self.assertEqual(result["count"], 2)
        self.assertEqual(
            [(row["path"], row["iri"]) for row in result["resources"]],
            [("wiki/alpha.md", f"{BASE_IRI}/wiki/alpha"), ("wiki/beta.md", f"{BASE_IRI}/wiki/beta")],
        )
        tool_names = [name for name, _ in self.client.calls]
        self.assertLess(tool_names.index("read_start_here"), tool_names.index("list_workspaces"))
        self.assertLess(tool_names.index("select_workspace"), tool_names.index("list_drifted_ids"))
        self.assertEqual(
            [args["text"] for name, args in self.client.calls if name == "find_resources"],
            ["Alpha note", "Beta graph label"],
        )

    def test_refuses_unregistered_workspace(self) -> None:
        self.client.registered = False
        with self.assertRaisesRegex(FolioMcpError, "not registered"):
            collect_inventory(self.client, WORKSPACE, load_notes(self.root, ""))

    def test_refuses_id_drift_before_collecting_resources(self) -> None:
        self.client.drifted = [{"path": "wiki/alpha.md"}]
        with self.assertRaisesRegex(FolioMcpError, "ID drift"):
            collect_inventory(self.client, WORKSPACE, load_notes(self.root, ""))
        self.assertFalse(any(name == "find_resources" for name, _ in self.client.calls))

    def test_refuses_missing_or_ambiguous_path_matches(self) -> None:
        notes = load_notes(self.root, "")
        self.client.resources["Alpha note"] = []
        with self.assertRaisesRegex(FolioMcpError, "no Markdown resource"):
            collect_inventory(self.client, WORKSPACE, notes)

        self.client = FakeFolioClient()
        self.client.resources["Alpha note"] = [
            {"label": "Alpha", "iri": f"{BASE_IRI}/alpha-a", "type": "MarkdownDocument", "path": "wiki/alpha.md"},
            {"label": "Alpha", "iri": f"{BASE_IRI}/alpha-b", "type": "MarkdownDocument", "path": "wiki/alpha.md"},
        ]
        with self.assertRaisesRegex(FolioMcpError, "conflicting IRIs"):
            collect_inventory(self.client, WORKSPACE, notes)

    def test_confirms_an_unresolved_projection_target_is_a_real_file(self) -> None:
        self.client.resources["Alpha note"] = [
            {
                "label": "Alpha note",
                "iri": f"{BASE_IRI}/wiki/alpha",
                "type": "UnresolvedWikiTarget",
                "path": "wiki/alpha.md",
            }
        ]
        self.client.resources["Beta note"] = [
            {
                "label": "Beta note",
                "iri": f"{BASE_IRI}/wiki/beta",
                "type": "MarkdownDocument",
                "path": "wiki/beta.md",
            }
        ]
        result = collect_inventory(self.client, WORKSPACE, load_notes(self.root, ""))
        self.assertEqual(result["resources"][0]["type"], "UnresolvedWikiTarget")
        self.assertIn(("read_file", {"path": "wiki/alpha.md"}), self.client.calls)

    def test_rejects_an_unresolved_placeholder_without_a_matching_file(self) -> None:
        self.client.resources["Alpha note"] = [
            {
                "label": "Alpha note",
                "iri": f"{BASE_IRI}/wiki/alpha",
                "type": "UnresolvedWikiTarget",
                "path": "wiki/alpha.md",
            }
        ]
        self.client.files["wiki/alpha.md"] = "# Different heading\n"
        with self.assertRaisesRegex(FolioMcpError, "read_file did not confirm"):
            collect_inventory(self.client, WORKSPACE, load_notes(self.root, ""))

    def test_confirms_domain_typed_source_resource_by_exact_path_and_heading(self) -> None:
        self.client.resources["Alpha note"] = [
            {
                "label": "Alpha note",
                "iri": f"{BASE_IRI}/wiki/alpha",
                "type": "source",
                "path": "wiki/alpha.md",
            }
        ]
        self.client.resources["Beta note"] = [
            {
                "label": "Beta note",
                "iri": f"{BASE_IRI}/wiki/beta",
                "type": "MarkdownDocument",
                "path": "wiki/beta.md",
            }
        ]
        result = collect_inventory(self.client, WORKSPACE, load_notes(self.root, ""))
        self.assertEqual(result["resources"][0]["type"], "source")
        self.assertIn(("read_file", {"path": "wiki/alpha.md"}), self.client.calls)

    def test_snapshot_path_prefix_and_title_validation(self) -> None:
        notes = load_notes(self.root, "candidate")
        self.assertEqual(notes[0], {"path": "candidate/wiki/alpha.md", "query": "Alpha note"})
        (self.notes_root / "gamma.md").write_text("Plain text without title\n", encoding="utf-8")
        notes = load_notes(self.root, "candidate")
        self.assertEqual(notes[-1], {"path": "candidate/wiki/gamma.md", "query": "gamma"})

    def test_inventory_confirms_filename_title_for_note_without_heading(self) -> None:
        path = self.notes_root / "gamma.md"
        content = "Plain text without title\n"
        path.write_text(content, encoding="utf-8")
        self.client.resources["gamma"] = [{
            "label": "gamma", "iri": f"{BASE_IRI}/wiki/gamma",
            "type": "UnresolvedWikiTarget", "path": "wiki/gamma.md",
        }]
        self.client.files["wiki/gamma.md"] = content

        result = collect_inventory(self.client, WORKSPACE, [{"path": "wiki/gamma.md", "query": "gamma"}])

        self.assertEqual(result["count"], 1)
        self.assertIn(("find_resources", {"text": "gamma", "limit": 20}), self.client.calls)

    def test_inventory_accepts_full_wiki_batch_but_refuses_more_than_limit(self) -> None:
        for index in range(19):
            (self.notes_root / f"note-{index:02}.md").write_text(f"# Note {index}\n", encoding="utf-8")
        self.assertEqual(len(load_notes(self.root, "")), 21)
        for index in range(21, 100):
            (self.notes_root / f"note-{index:02}.md").write_text(f"# Note {index}\n", encoding="utf-8")
        self.assertEqual(len(load_notes(self.root, "")), 100)
        (self.notes_root / "note-over-limit.md").write_text("# Over limit\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "above the 100-note limit"):
            load_notes(self.root, "")

    def test_decodes_server_sent_event_json(self) -> None:
        payload = '{"jsonrpc":"2.0","id":7,"result":{"ok":true}}'
        response = FolioMcpClient._decode_response(f"id: 0\ndata: \n\ndata: {payload}\n\n")
        self.assertEqual(response["result"], {"ok": True})


if __name__ == "__main__":
    unittest.main()
