from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.prepare_post_ingest_update import completed_ingest_paths, parse_paths, prepare


def ingest_result(paths: list[str], **overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "schema": "claude-obsidian.transaction-result.v1",
        "status": "complete",
        "operation_id": "ingest-test-1",
        "operation_type": "ingest",
        "changed_paths": paths,
    }
    value.update(overrides)
    return value


class PreparePostIngestUpdateTests(unittest.TestCase):
    def test_selects_only_changed_paths_in_the_reviewed_scope(self) -> None:
        result = prepare(
            ingest_result([
                "wiki/new-note.md",
                "wiki/index.md",
                "wiki/log.md",
                "wiki/sources.md",
                ".raw/source.txt",
            ]),
            ["wiki/new-note.md", "wiki/index.md", "inbox/old.md"],
        )
        self.assertEqual(["wiki/index.md", "wiki/new-note.md"], result["update_paths"])
        self.assertEqual(["wiki/log.md", "wiki/sources.md"], result["out_of_scope_markdown_paths"])
        self.assertEqual([".raw/source.txt"], result["other_changed_paths"])
        self.assertEqual([["wiki/index.md", "wiki/new-note.md"]], result["batches"])

    def test_splits_delta_into_batches_of_ten(self) -> None:
        paths = [f"wiki/note-{index:02}.md" for index in range(23)]
        result = prepare(ingest_result(paths), paths)
        self.assertEqual([10, 10, 3], [len(batch) for batch in result["batches"]])

    def test_empty_scope_delta_produces_no_batches(self) -> None:
        result = prepare(ingest_result(["wiki/log.md"]), ["wiki/old.md"])
        self.assertEqual([], result["update_paths"])
        self.assertEqual([], result["batches"])

    def test_requires_completed_ingest_result(self) -> None:
        for overrides in (
            {"status": "failed"},
            {"operation_type": "save"},
            {"schema": "other"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    completed_ingest_paths(ingest_result(["wiki/a.md"], **overrides))

    def test_manifest_rejects_traversal_hidden_and_non_markdown_paths(self) -> None:
        for path in ("wiki/../secret.md", "wiki/.private.md", "wiki/a.txt", "/wiki/a.md"):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as temp:
                manifest = Path(temp) / "paths.mdpaths"
                manifest.write_text(path + "\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    parse_paths(manifest)

    def test_cli_writes_owner_only_manifests_and_plan_outside_vault(self) -> None:
        from scripts.prepare_post_ingest_update import main
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            vault = root / "vault"
            vault.mkdir()
            result_file = root / "result.json"
            result_file.write_text(json.dumps(ingest_result(["wiki/a.md"])), encoding="utf-8")
            full = root / "full.mdpaths"
            full.write_text("wiki/a.md\n", encoding="utf-8")
            output = root / "run"
            with patch("sys.argv", [
                "prepare_post_ingest_update.py",
                "--ingest-result", str(result_file),
                "--full-manifest", str(full),
                "--output-dir", str(output),
                "--vault-root", str(vault),
            ]):
                self.assertEqual(0, main())
            self.assertEqual("wiki/a.md\n", (output / "delta-001.mdpaths").read_text(encoding="utf-8"))
            self.assertEqual(0o600, (output / "delta-001.mdpaths").stat().st_mode & 0o777)
            self.assertTrue((output / "post-ingest-plan.json").is_file())


if __name__ == "__main__":
    unittest.main()
