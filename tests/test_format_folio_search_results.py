from __future__ import annotations

import unittest

from scripts.format_folio_search_results import format_search_results


class FormatFolioSearchResultsTests(unittest.TestCase):
    def test_deduplicates_by_path_and_keeps_first_folio_rank(self) -> None:
        formatted = format_search_results(
            {
                "mode": "hybrid",
                "hits": [
                    {"path": "wiki/entities/Cardinal.md", "score": 0.8, "section": {"headingPath": ["Overview"]}},
                    {"path": "inbox/Cardinal quick note.md", "score": 0.9},
                    {"path": "wiki/entities/Cardinal.md", "score": 0.95, "section": {"headingPath": ["Details"]}},
                    {"path": "./wiki/other.md", "score": 0.7},
                ],
            }
        )

        self.assertEqual(formatted["mode"], "hybrid")
        self.assertEqual([hit["path"] for hit in formatted["wiki"]], ["wiki/entities/Cardinal.md", "./wiki/other.md"])
        self.assertEqual(formatted["wiki"][0]["folio_rank"], 1)
        self.assertEqual(formatted["wiki"][0]["section"]["headingPath"], ["Overview"])
        self.assertEqual([hit["path"] for hit in formatted["inbox"]], ["inbox/Cardinal quick note.md"])
        self.assertEqual(formatted["inbox"][0]["folio_rank"], 2)

    def test_keeps_guidance_and_pathless_hits_outside_content_lanes(self) -> None:
        formatted = format_search_results(
            {
                "hits": [
                    {"path": "AGENTS.md", "score": 0.9},
                    {"path": ".claude/skills/folio/SKILL.md", "score": 0.8},
                    {"score": 0.7, "nameMatch": True},
                    {"path": "project/notes.md", "score": 0.6},
                ]
            }
        )

        self.assertEqual([hit["path"] for hit in formatted["guidance"]], ["AGENTS.md", ".claude/skills/folio/SKILL.md"])
        self.assertEqual([hit["folio_rank"] for hit in formatted["pathless"]], [3])
        self.assertEqual([hit["path"] for hit in formatted["other"]], ["project/notes.md"])
        self.assertEqual(formatted["wiki"], [])
        self.assertEqual(formatted["inbox"], [])

    def test_missing_hits_returns_empty_lanes(self) -> None:
        formatted = format_search_results({"mode": "keyword"})

        self.assertEqual(formatted, {
            "mode": "keyword",
            "wiki": [],
            "inbox": [],
            "other": [],
            "guidance": [],
            "pathless": [],
        })

    def test_rejects_malformed_hits(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be a list"):
            format_search_results({"hits": "not a list"})
        with self.assertRaisesRegex(ValueError, "hit 1 must be an object"):
            format_search_results({"hits": ["not an object"]})


if __name__ == "__main__":
    unittest.main()
