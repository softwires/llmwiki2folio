from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts.materialize_export_bundle import materialize


class MaterializeExportBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(dir="/private/tmp")
        self.root = Path(self.temp.name)
        self.bundle_path = self.root / "bundle.json"
        self.output = self.root / "snapshot"
        self.content = "---\naddress: syn-test-001\n---\n# Test\n\nBody.\n"
        self.record = {
            "source_path": "wiki/test.md",
            "size_bytes": len(self.content.encode()),
            "sha256": hashlib.sha256(self.content.encode()).hexdigest(),
            "content": self.content,
        }
        self.write_bundle([self.record])

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_bundle(self, records: list[dict[str, object]]) -> None:
        total_bytes = sum(len(str(record.get("content", "")).encode()) for record in records)
        bundle = {
            "format": "folio-candidate-export.v1",
            "count": len(records),
            "total_bytes": total_bytes,
            "records": records,
        }
        self.bundle_path.write_text(json.dumps(bundle), encoding="utf-8")

    def test_materializes_hash_checked_snapshot_with_private_permissions(self) -> None:
        result = materialize(self.bundle_path, self.output)
        destination = self.output / "wiki" / "test.md"
        self.assertEqual(destination.read_text(encoding="utf-8"), self.content)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["total_bytes"], len(self.content.encode()))
        self.assertEqual(os.stat(self.output).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(destination).st_mode & 0o777, 0o600)

    def test_materializes_an_explicitly_listed_inbox_note(self) -> None:
        inbox_record = dict(self.record, source_path="inbox/ShortCut-AI-Summaries/example.md")
        self.write_bundle([inbox_record])
        result = materialize(self.bundle_path, self.output)
        self.assertEqual(
            (self.output / "inbox" / "ShortCut-AI-Summaries" / "example.md").read_text(encoding="utf-8"),
            self.content,
        )
        self.assertEqual(result["records"][0]["source_path"], inbox_record["source_path"])

    def test_rejects_top_level_paths_outside_approved_areas(self) -> None:
        bad = dict(self.record, source_path="archive/example.md")
        self.write_bundle([bad])
        with self.assertRaisesRegex(ValueError, "unsafe Markdown path"):
            materialize(self.bundle_path, self.output)

    def test_rejects_hash_mismatch(self) -> None:
        bad = dict(self.record, sha256="0" * 64)
        self.write_bundle([bad])
        with self.assertRaisesRegex(ValueError, "hash does not match"):
            materialize(self.bundle_path, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_path_escape(self) -> None:
        bad = dict(self.record, source_path="wiki/../../outside.md")
        self.write_bundle([bad])
        with self.assertRaisesRegex(ValueError, "unsafe Markdown path"):
            materialize(self.bundle_path, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_duplicate_paths(self) -> None:
        self.write_bundle([self.record, self.record])
        with self.assertRaisesRegex(ValueError, "duplicate path"):
            materialize(self.bundle_path, self.output)

    def test_refuses_existing_destination(self) -> None:
        self.output.mkdir()
        with self.assertRaisesRegex(ValueError, "already exists"):
            materialize(self.bundle_path, self.output)


if __name__ == "__main__":
    unittest.main()
