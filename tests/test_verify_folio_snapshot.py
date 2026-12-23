from __future__ import annotations

import unittest

from scripts.verify_folio_snapshot import without_generated_id


class VerifyFolioSnapshotTests(unittest.TestCase):
    def test_removes_matching_folio_id_from_existing_frontmatter(self) -> None:
        content = "---\naddress: stable-001\nid: /wiki/topic\ntitle: Topic\n---\n# Topic\n"
        expected = "---\naddress: stable-001\ntitle: Topic\n---\n# Topic\n"
        self.assertEqual(without_generated_id(content, "wiki/topic.md"), expected)

    def test_removes_folio_id_only_frontmatter_for_a_note_without_yaml(self) -> None:
        content = "---\nid: /inbox/topic\n---\n# Topic\n"
        self.assertEqual(without_generated_id(content, "inbox/topic.md"), "# Topic\n")

    def test_preserves_an_id_that_does_not_match_the_workspace_path(self) -> None:
        content = "---\nid: user-owned-id\n---\n# Topic\n"
        self.assertEqual(without_generated_id(content, "inbox/topic.md"), content)


if __name__ == "__main__":
    unittest.main()
