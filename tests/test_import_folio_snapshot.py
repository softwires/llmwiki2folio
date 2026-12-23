from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.import_folio_snapshot import load_snapshot


class ImportSnapshotTests(unittest.TestCase):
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
