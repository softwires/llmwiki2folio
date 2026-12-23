from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.project_wikilinks import generate_projection, load_identity_map


BASE_IRI = "https://example.org/my-semantic-package"
PATH_PREFIX = "refresh-projection-test"
FIXTURES = Path(__file__).parent / "fixtures" / "projection-refresh"


class ProjectionRefreshTests(unittest.TestCase):
    def test_generation_is_deterministic_and_traces_source_hashes(self) -> None:
        source_root = FIXTURES / "v1"
        first = generate_projection(source_root, BASE_IRI, PATH_PREFIX)
        second = generate_projection(source_root, BASE_IRI, PATH_PREFIX)

        self.assertEqual(first, second)
        self.assertIn('linkproj:sourceAddress "syn-source-001"', first)
        self.assertIn('linkproj:resolutionStatus "resolved"', first)
        self.assertIn('linkproj:sourceSHA256 "', first)

    def test_refresh_removes_stale_source_and_target_edges(self) -> None:
        initial = generate_projection(FIXTURES / "v1", BASE_IRI, PATH_PREFIX)
        refreshed = generate_projection(FIXTURES / "v2", BASE_IRI, PATH_PREFIX)

        self.assertIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/source> dct:references <{BASE_IRI}/{PATH_PREFIX}/wiki/target> .",
            initial,
        )
        self.assertNotIn(f"<{BASE_IRI}/{PATH_PREFIX}/wiki/source>", refreshed)
        self.assertIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/source-renamed> dct:references <{BASE_IRI}/{PATH_PREFIX}/wiki/target-renamed> .",
            refreshed,
        )
        self.assertNotIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/target-renamed> a linkproj:UnresolvedWikiTarget",
            refreshed,
        )
        self.assertIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/target> a linkproj:UnresolvedWikiTarget .",
            refreshed,
        )
        self.assertIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/to-delete> a linkproj:UnresolvedWikiTarget .",
            refreshed,
        )

    def test_identity_map_preserves_resource_iris_across_renames(self) -> None:
        identity_map = {
            "syn-delete-inbound-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/deletion-inbound",
            "syn-inbound-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/inbound",
            "syn-source-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/source",
            "syn-target-001": f"{BASE_IRI}/{PATH_PREFIX}/wiki/target",
        }

        refreshed = generate_projection(FIXTURES / "v2", BASE_IRI, PATH_PREFIX, identity_map)

        self.assertIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/source> dct:references "
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/target> .",
            refreshed,
        )
        self.assertIn(
            f"linkproj:sourceDocument <{BASE_IRI}/{PATH_PREFIX}/wiki/source> ;",
            refreshed,
        )
        self.assertIn(
            f"linkproj:targetDocument <{BASE_IRI}/{PATH_PREFIX}/wiki/target> ;",
            refreshed,
        )
        self.assertIn('linkproj:targetAddress "syn-target-001"', refreshed)
        self.assertIn('linkproj:targetPath "refresh-projection-test/wiki/target-renamed.md"', refreshed)
        self.assertNotIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/source-renamed> dct:references",
            refreshed,
        )
        self.assertIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/inbound> dct:references "
            f"<{BASE_IRI}/projection/unresolved-wiki-targets/{PATH_PREFIX}%2Fwiki%2Ftarget.md> .",
            refreshed,
        )
        self.assertNotIn(
            f"<{BASE_IRI}/{PATH_PREFIX}/wiki/target> a linkproj:UnresolvedWikiTarget .",
            refreshed,
        )

    def test_identity_map_must_cover_exactly_the_snapshot_addresses(self) -> None:
        incomplete = {"syn-source-001": f"{BASE_IRI}/source"}
        with self.assertRaisesRegex(ValueError, "missing snapshot identities"):
            generate_projection(FIXTURES / "v1", BASE_IRI, PATH_PREFIX, incomplete)

        complete = {
            "syn-delete-inbound-001": f"{BASE_IRI}/deletion-inbound",
            "syn-inbound-001": f"{BASE_IRI}/inbound",
            "syn-source-001": f"{BASE_IRI}/source",
            "syn-target-001": f"{BASE_IRI}/target",
            "syn-to-delete-001": f"{BASE_IRI}/to-delete",
            "stale-address": f"{BASE_IRI}/stale",
        }
        with self.assertRaisesRegex(ValueError, "identities absent from snapshot"):
            generate_projection(FIXTURES / "v1", BASE_IRI, PATH_PREFIX, complete)

    def test_folio_id_can_join_an_inbox_resource_to_the_projection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "wiki").mkdir()
            inbox = root / "inbox"
            inbox.mkdir()
            (root / "wiki" / "source.md").write_text(
                "---\naddress: source-001\n---\n# Source\n\n[[inbox/target]]\n",
                encoding="utf-8",
            )
            (inbox / "target.md").write_text(
                "---\nid: /inbox/target.md\n---\n# Target\n\n[[wiki/source]]\n",
                encoding="utf-8",
            )
            source_iri = f"{BASE_IRI}/wiki/source-current"
            target_iri = f"{BASE_IRI}/inbox/target-current"
            projection = generate_projection(
                root,
                BASE_IRI,
                identity_map={"source-001": source_iri, "id:/inbox/target.md": target_iri},
            )

            self.assertIn(f"<{source_iri}> dct:references <{target_iri}> .", projection)
            self.assertIn('linkproj:targetIdentifier "id:/inbox/target.md"', projection)
            self.assertIn('linkproj:sourceIdentifier "id:/inbox/target.md"', projection)

    def test_path_identity_can_join_an_inbox_note_without_frontmatter_identifier(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "wiki").mkdir()
            (root / "inbox").mkdir()
            (root / "wiki" / "source.md").write_text(
                "---\naddress: source-001\n---\n# Source\n\n[[inbox/target]]\n",
                encoding="utf-8",
            )
            (root / "inbox" / "target.md").write_text("# Target\n", encoding="utf-8")
            target_iri = f"{BASE_IRI}/inbox/target-current"
            projection = generate_projection(
                root,
                BASE_IRI,
                identity_map={"source-001": f"{BASE_IRI}/wiki/source", "path:inbox/target.md": target_iri},
            )
            self.assertIn(f"<{BASE_IRI}/wiki/source> dct:references <{target_iri}> .", projection)
            self.assertIn('linkproj:targetIdentifier "path:inbox/target.md"', projection)

    def test_identity_map_loader_rejects_duplicate_or_invalid_entries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "identity-map.json"
            path.write_text('{"same": "https://example.org/a", "same": "https://example.org/b"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate address"):
                load_identity_map(path)

            path.write_text('{"syn-source-001": "relative/path"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "absolute IRI"):
                load_identity_map(path)

            path.write_text(
                '{"syn-source-001": "https://example.org/shared", '
                '"syn-target-001": "https://example.org/shared"}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "same IRI more than once"):
                load_identity_map(path)

    def test_failed_candidate_leaves_active_projection_available_for_recovery(self) -> None:
        active = generate_projection(FIXTURES / "v1", BASE_IRI, PATH_PREFIX)
        active_before_failure = active

        with tempfile.TemporaryDirectory() as temporary:
            bad_root = Path(temporary)
            (bad_root / "source.md").write_text(
                '---\naddress: "syn-bad-001"\n---\n[[../../outside]]\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "escapes the snapshot"):
                generate_projection(bad_root, BASE_IRI)

        self.assertEqual(active, active_before_failure)
        recovered = generate_projection(FIXTURES / "v2", BASE_IRI, PATH_PREFIX)
        self.assertIn(f"<{BASE_IRI}/{PATH_PREFIX}/wiki/source-renamed>", recovered)
        self.assertNotEqual(recovered, active)

    def test_heading_and_block_targets_fail_closed(self) -> None:
        for target in ("wiki/target#Section", "wiki/target^block-id"):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "source.md").write_text(
                    f'---\naddress: "syn-source"\n---\n[[{target}]]\n',
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(ValueError, "outside this pilot"):
                    generate_projection(root, BASE_IRI)

    def test_explicit_paths_disambiguate_duplicate_basenames_and_keep_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "wiki" / "a").mkdir(parents=True)
            (root / "wiki" / "b").mkdir(parents=True)
            (root / "wiki" / "a" / "Topic.md").write_text(
                '---\naddress: "syn-topic-a"\n---\n# Topic A\n', encoding="utf-8"
            )
            (root / "wiki" / "b" / "Topic.md").write_text(
                '---\naddress: "syn-topic-b"\n---\n# Topic B\n', encoding="utf-8"
            )
            (root / "wiki" / "source.md").write_text(
                '---\naddress: "syn-alias-source"\n---\n'
                "[[edge-cases/wiki/a/Topic.md|Alpha topic]] and "
                "[[edge-cases/wiki/b/Topic|Beta topic]].\n",
                encoding="utf-8",
            )

            projection = generate_projection(root, BASE_IRI, "edge-cases")

        source = f"{BASE_IRI}/edge-cases/wiki/source"
        alpha = f"{BASE_IRI}/edge-cases/wiki/a/Topic"
        beta = f"{BASE_IRI}/edge-cases/wiki/b/Topic"
        self.assertIn(f"<{source}> dct:references <{alpha}> .", projection)
        self.assertIn(f"<{source}> dct:references <{beta}> .", projection)
        self.assertIn('linkproj:displayText "Alpha topic"', projection)
        self.assertIn('linkproj:displayText "Beta topic"', projection)

    def test_pathless_and_broken_links_stay_unresolved_and_plain_mentions_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "wiki" / "nested").mkdir(parents=True)
            (root / "wiki" / "nested" / "Target.md").write_text(
                '---\naddress: "syn-nested-target"\n---\n# Target\n', encoding="utf-8"
            )
            (root / "wiki" / "source.md").write_text(
                '---\naddress: "syn-unresolved-source"\n---\n'
                "Plain mention of wiki/nested/Target.md.\n"
                "[[Target|pathless alias]]\n"
                "[[edge-cases/wiki/missing|missing target]]\n",
                encoding="utf-8",
            )

            projection = generate_projection(root, BASE_IRI, "edge-cases")

        source = f"{BASE_IRI}/edge-cases/wiki/source"
        self.assertNotIn(f"<{source}> dct:references <{BASE_IRI}/edge-cases/wiki/nested/Target> .", projection)
        self.assertIn('linkproj:targetPath "Target.md"', projection)
        self.assertIn('linkproj:resolutionStatus "unresolved"', projection)
        self.assertIn('linkproj:rawText "edge-cases/wiki/missing|missing target"', projection)
        source_edges = [line for line in projection.splitlines() if line.startswith(f"<{source}> dct:references")]
        self.assertEqual(len(source_edges), 2)

    def test_yaml_aliases_are_not_used_for_pathless_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "wiki" / "nested").mkdir(parents=True)
            (root / "wiki" / "nested" / "Target.md").write_text(
                '---\naddress: "syn-yaml-alias-target"\naliases: ["Favorite"]\n---\n# Target\n',
                encoding="utf-8",
            )
            (root / "wiki" / "source.md").write_text(
                '---\naddress: "syn-yaml-alias-source"\n---\n[[Favorite]]\n',
                encoding="utf-8",
            )

            projection = generate_projection(root, BASE_IRI, "edge-cases")

        source = f"{BASE_IRI}/edge-cases/wiki/source"
        actual_target = f"{BASE_IRI}/edge-cases/wiki/nested/Target"
        self.assertNotIn(f"<{source}> dct:references <{actual_target}> .", projection)
        self.assertIn('linkproj:targetPath "Favorite.md"', projection)
        self.assertIn('linkproj:resolutionStatus "unresolved"', projection)

    def test_escaped_wikilink_delimiters_fail_closed_or_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "source.md").write_text(
                '---\naddress: "syn-escaped-source"\n---\n\\[[wiki/target]]\n',
                encoding="utf-8",
            )
            projection = generate_projection(root, BASE_IRI)
            source = f"{BASE_IRI}/source"
            source_edges = [line for line in projection.splitlines() if line.startswith(f"<{source}> dct:references")]
            self.assertEqual(source_edges, [])

            (root / "source.md").write_text(
                '---\naddress: "syn-escaped-source"\n---\n[[wiki/target\\|alias]]\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "unsupported or absolute wikilink target"):
                generate_projection(root, BASE_IRI)

    def test_case_mismatched_target_stays_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "wiki").mkdir()
            (root / "wiki" / "Target.md").write_text(
                '---\naddress: "syn-case-target"\n---\n# Target\n', encoding="utf-8"
            )
            (root / "wiki" / "source.md").write_text(
                '---\naddress: "syn-case-source"\n---\n[[edge-cases/wiki/target]]\n',
                encoding="utf-8",
            )

            projection = generate_projection(root, BASE_IRI, "edge-cases")

        source = f"{BASE_IRI}/edge-cases/wiki/source"
        actual_target = f"{BASE_IRI}/edge-cases/wiki/Target"
        wrong_case_target = f"{BASE_IRI}/edge-cases/wiki/target"
        self.assertNotIn(f"<{source}> dct:references <{actual_target}> .", projection)
        self.assertIn(f"<{source}> dct:references <{wrong_case_target}> .", projection)
        self.assertIn(f"<{wrong_case_target}> a linkproj:UnresolvedWikiTarget .", projection)


if __name__ == "__main__":
    unittest.main()
