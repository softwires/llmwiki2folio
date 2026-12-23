from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.build_folio_identity_map import build_identity_map, load_folio_inventory


BASE_IRI = "https://example.org/folio-candidate"
PATH_PREFIX = "candidate-snapshot/v2"
V2 = Path(__file__).parent / "fixtures" / "projection-refresh" / "v2"


class BuildFolioIdentityMapTests(unittest.TestCase):
    def test_builds_address_map_from_folio_resource_inventory(self) -> None:
        inventory = {
            f"{PATH_PREFIX}/{path.relative_to(V2).as_posix()}": (
                f"{BASE_IRI}/{PATH_PREFIX}/{path.relative_to(V2).with_suffix('').as_posix()}"
            )
            for path in V2.rglob("*.md")
        }
        result = build_identity_map(V2, inventory, PATH_PREFIX)
        self.assertEqual(
            result,
            {
                "syn-delete-inbound-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/deletion-inbound",
                "syn-inbound-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/inbound",
                "syn-source-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/source-renamed",
                "syn-target-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/target-renamed",
            },
        )

    def test_renamed_paths_can_map_to_preserved_older_iris(self) -> None:
        inventory = {
            f"{PATH_PREFIX}/wiki/deletion-inbound.md": f"{BASE_IRI}/{PATH_PREFIX}/wiki/deletion-inbound",
            f"{PATH_PREFIX}/wiki/inbound.md": f"{BASE_IRI}/{PATH_PREFIX}/wiki/inbound",
            f"{PATH_PREFIX}/wiki/source-renamed.md": f"{BASE_IRI}/{PATH_PREFIX}/wiki/source",
            f"{PATH_PREFIX}/wiki/target-renamed.md": f"{BASE_IRI}/{PATH_PREFIX}/wiki/target",
        }
        result = build_identity_map(V2, inventory, PATH_PREFIX)
        self.assertEqual(result["syn-source-001"], f"{BASE_IRI}/{PATH_PREFIX}/wiki/source")
        self.assertEqual(result["syn-target-001"], f"{BASE_IRI}/{PATH_PREFIX}/wiki/target")

    def test_missing_path_fails(self) -> None:
        with self.assertRaisesRegex(ValueError, "no resource at these snapshot paths"):
            build_identity_map(V2, {}, PATH_PREFIX)

    def test_folio_id_can_identify_a_note_without_source_address_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            note = root / "inbox" / "target.md"
            note.parent.mkdir(parents=True)
            note.write_text("---\nid: /inbox/target.md\n---\n# Target\n", encoding="utf-8")
            expected_iri = f"{BASE_IRI}/inbox/target"
            result = build_identity_map(note.parent.parent, {"inbox/target.md": expected_iri})
            self.assertEqual(result, {"id:/inbox/target.md": expected_iri})

    def test_workspace_path_can_identify_a_note_without_address_or_id(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            note = root / "inbox" / "target.md"
            note.parent.mkdir(parents=True)
            note.write_text("# Target\n", encoding="utf-8")
            expected_iri = f"{BASE_IRI}/inbox/target"
            result = build_identity_map(note.parent.parent, {"inbox/target.md": expected_iri})
            self.assertEqual(result, {"path:inbox/target.md": expected_iri})

    def test_inventory_loader_reads_find_resources_result(self) -> None:
        expected = f"{BASE_IRI}/{PATH_PREFIX}/wiki/source-renamed"
        payload = {
            "resources": [
                {"iri": expected, "path": f"{PATH_PREFIX}/wiki/source-renamed.md", "type": "MarkdownDocument"}
            ]
        }
        with tempfile.TemporaryDirectory() as temporary:
            inventory_path = Path(temporary) / "folio-inventory.json"
            inventory_path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(load_folio_inventory(inventory_path), {f"{PATH_PREFIX}/wiki/source-renamed.md": expected})

    def test_inventory_loader_rejects_duplicate_or_non_iri_bindings(self) -> None:
        duplicate = f"{BASE_IRI}/wiki/source"
        path = f"{PATH_PREFIX}/wiki/source.md"
        with tempfile.TemporaryDirectory() as temporary:
            inventory_path = Path(temporary) / "folio-inventory.json"
            inventory_path.write_text(
                json.dumps(
                    {
                        "resources": [
                            {"iri": duplicate, "path": path, "type": "MarkdownDocument"},
                            {
                                "iri": f"{BASE_IRI}/wiki/source-renamed",
                                "path": path,
                                "type": "MarkdownDocument",
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "one path to multiple IRIs"):
                load_folio_inventory(inventory_path)

            inventory_path.write_text(
                json.dumps(
                    {"resources": [{"iri": "relative/path", "path": path, "type": "MarkdownDocument"}]}
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "invalid IRI"):
                load_folio_inventory(inventory_path)

    def test_inventory_loader_keeps_path_matched_unresolved_targets(self) -> None:
        path = "inbox/target.md"
        iri = f"{BASE_IRI}/inbox/target"
        with tempfile.TemporaryDirectory() as temporary:
            inventory_path = Path(temporary) / "folio-inventory.json"
            inventory_path.write_text(
                json.dumps(
                    {
                        "resources": [
                            {"iri": iri, "path": path, "type": "UnresolvedWikiTarget"}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(load_folio_inventory(inventory_path), {path: iri})

    def test_inventory_loader_accepts_a_path_matched_domain_typed_source(self) -> None:
        path = "wiki/source.md"
        iri = f"{BASE_IRI}/wiki/source"
        with tempfile.TemporaryDirectory() as temporary:
            inventory_path = Path(temporary) / "folio-inventory.json"
            inventory_path.write_text(
                json.dumps({"resources": [{"iri": iri, "path": path, "type": "source"}]}),
                encoding="utf-8",
            )
            self.assertEqual(load_folio_inventory(inventory_path), {path: iri})


if __name__ == "__main__":
    unittest.main()
