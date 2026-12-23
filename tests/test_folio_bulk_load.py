from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.folio_bulk_load import normalize_folio_header_links, plan_export


class FolioBulkLoadTests(unittest.TestCase):
    def test_normalizes_related_wikilink_to_encoded_relative_folio_path(self) -> None:
        content = '---\ntitle: Project workflow\nrelated:\n  - "[[wiki/Project working agreement]]"\n---\n# Project workflow\n'

        normalized = normalize_folio_header_links(content, "wiki/Project workflow.md")

        self.assertIn('  - "Project%20working%20agreement"\n', normalized)
        self.assertNotIn("[[wiki/Project working agreement]]", normalized)

    def test_adds_filename_as_folio_title_when_document_has_no_title(self) -> None:
        normalized = normalize_folio_header_links("Body without a heading.\n", "wiki/Untitled note.md")

        self.assertTrue(normalized.startswith('---\ntitle: "Untitled note"\n---\n'))
        self.assertTrue(normalized.endswith("Body without a heading.\n"))

    def test_plans_more_than_one_import_batch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "vault"
            notes = root / "wiki"
            notes.mkdir(parents=True)
            manifest = Path(temporary) / "manifest.txt"
            paths = [f"wiki/note-{index:02}.md" for index in range(23)]
            for index, relative in enumerate(paths):
                (root / relative).write_text(f"# Note {index}\n\nSynthetic body.\n", encoding="utf-8")
            manifest.write_text("\n".join(paths) + "\n", encoding="utf-8")

            plan, bundles = plan_export(root, manifest)

            self.assertEqual(plan["count"], 23)
            self.assertEqual([batch["count"] for batch in plan["batches"]], [10, 10, 3])
            self.assertEqual([len(bundle["records"]) for bundle in bundles], [10, 10, 3])
            self.assertTrue(all(batch["total_bytes"] <= 2 * 1024 * 1024 for batch in plan["batches"]))
            self.assertEqual([record["source_path"] for record in plan["records"]], paths)


if __name__ == "__main__":
    unittest.main()
