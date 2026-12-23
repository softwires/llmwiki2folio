from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.export_candidates import approved_paths, checked_file, make_bundle_from_paths


class ExportCandidateTests(unittest.TestCase):
    def test_bundle_uses_filename_as_title_when_document_has_no_title(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
            root = Path(temp) / "vault"
            root.mkdir()
            (root / "Untitled note.md").write_text("Body without a heading.\n", encoding="utf-8")

            bundle = make_bundle_from_paths(root, ["Untitled note.md"])

            self.assertEqual(bundle["records"][0]["title"], "Untitled note")

    def test_reads_explicit_wiki_and_inbox_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "candidates.md"
            path.write_text(
                "| `wiki/concepts/example.md` | 10 | wiki |\n"
                "| `inbox/ShortCut-AI-Summaries/example.md` | 20 | approved inbox target |\n",
                encoding="utf-8",
            )
            self.assertEqual(
                approved_paths(path),
                ["wiki/concepts/example.md", "inbox/ShortCut-AI-Summaries/example.md"],
            )

    def test_accepts_paths_from_a_custom_vault_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "candidates.md"
            path.write_text("| `references/example.md` | 10 | source note |\n", encoding="utf-8")
            self.assertEqual(approved_paths(path), ["references/example.md"])

    def test_rejects_manifest_paths_that_escape_the_vault(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "vault"
            root.mkdir()
            with self.assertRaisesRegex(ValueError, "unsafe candidate path"):
                checked_file(root, "../outside.md")

    def test_default_candidate_list_limit_is_ten(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "candidates.txt"
            path.write_text("".join(f"wiki/note-{index}.md\n" for index in range(11)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "10-file limit"):
                approved_paths(path)


if __name__ == "__main__":
    unittest.main()
