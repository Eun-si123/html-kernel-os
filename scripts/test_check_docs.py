"""Document link validator behavior; avoid false PASS on broken paths."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_docs import (boot_lab_demo_count, document_paths, heading_anchors, local_links,
                        repository_docs, validate_boot_lab_demo_counts, validate_file,
                        validate_repository)


class DocumentationTests(unittest.TestCase):
    def test_links_in_code_blocks_are_not_links(self):
        content = "[ok](docs/a.md)\n```bash\n[bad](never.md)\n```\n"
        self.assertEqual(local_links(content), ["docs/a.md"])

    def test_missing_and_path_escape_report_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                "[bad](missing.md) [escape](../../etc/hosts)\n")
            errors = validate_file(root, "README.md")
            self.assertEqual(len(errors), 2)

    def test_existing_directory_and_remote_links_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs" / "STATUS.md").write_text("ok\n")
            (root / "README.md").write_text(
                "[local](docs/STATUS.md) [dir](docs/) "
                "[remote](https://example.org)\n")
            self.assertEqual(validate_file(root, "README.md"), [])

    def test_multiline_link_text_is_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "target.md").write_text("ok\n")
            (root / "README.md").write_text(
                "See [the\nprototype](target.md) and [gone](missing.md).\n")
            self.assertEqual(local_links("[the\nprototype](target.md)"), ["target.md"])
            errors = validate_file(root, "README.md")
            self.assertEqual(len(errors), 1)
            self.assertIn("missing.md", errors[0])

    def test_images_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "shot.png").write_bytes(b"x")
            (root / "README.md").write_text(
                "![found](shot.png) ![gone](missing.png)\n")
            errors = validate_file(root, "README.md")
            self.assertEqual(len(errors), 1)
            self.assertIn("missing.png", errors[0])

    def test_fenced_template_placeholders_are_not_links(self):
        content = ("```md\n[<owner doc>](<path>)\n[N2 §<n>](N2_NATIVE_BACKEND.md)\n```\n"
                   "[real](other.md)\n")
        self.assertEqual(local_links(content), ["other.md"])


class SectionAnchorTests(unittest.TestCase):
    def test_anchor_only_links_use_heading_slugs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                "## Foo Bar\n[ok](#foo-bar) [bad](#nope)\n")
            errors = validate_file(root, "README.md")
            self.assertEqual(errors, ["README.md: broken anchor #nope"])

    def test_headings_and_anchors_in_code_blocks_are_ignored(self):
        content = "## Real\n```md\n## Fake\n[ok](#fake) [bad](never.md)\n```\n[go](#real)\n"
        self.assertEqual(local_links(content), ["#real"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(content)
            self.assertEqual(validate_file(root, "README.md"), [])

    def test_cross_document_anchors_follow_github_slugs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "other.md").write_text(
                "## 15. N2.11 — no frame for a register-only leaf, and a branchless"
                " single-assignment `<if>`\n")
            (root / "README.md").write_text(
                "[ok](other.md#15-n211--no-frame-for-a-register-only-leaf-and-a-branchless"
                "-single-assignment-if) "
                "[bad](other.md#15-n211-no-frame-for-a-register-only-leaf-and-a-branchless"
                "-single-assignment-if)\n")
            errors = validate_file(root, "README.md")
            self.assertEqual(errors, [
                "README.md: broken anchor other.md#15-n211-no-frame-for-a-register-only-leaf"
                "-and-a-branchless-single-assignment-if"])

    def test_explicit_html_id_is_an_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                '<a id="custom-spot"></a>\n[jump](#custom-spot) [bad](#Custom-Spot)\n')
            errors = validate_file(root, "README.md")
            self.assertEqual(errors, ["README.md: broken anchor #Custom-Spot"])

    def test_line_anchors_on_non_markdown_targets_are_range_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "script.py").write_text("a\nb\nc\n")
            (root / "README.md").write_text(
                "[ok](script.py#L2-L3) [ok2](script.py#L1) [bad](script.py#L4)\n")
            errors = validate_file(root, "README.md")
            self.assertEqual(errors, ["README.md: invalid line anchor script.py#L4"])

    def test_real_headings_produce_their_known_github_anchors(self):
        # Expected anchors were observed on GitHub's rendered blob pages.
        cases = [
            ("## Plain-language goal / 한국어 설명", "plain-language-goal--한국어-설명"),
            ("## Milestone gates / next steps", "milestone-gates--next-steps"),
            ("## 9. Grammar-constrained decoding, and the token bug fixed at the source"
             " — 2026-12-15",
             "9-grammar-constrained-decoding-and-the-token-bug-fixed-at-the-source--2026-12-15"),
            ("## N2.14 — shorter encodings: −12.5 % corpus `.text`, unchanged time"
             " (2026-12-15)",
             "n214--shorter-encodings-125--corpus-text-unchanged-time-2026-12-15"),
            ("## N2.22 — a self xorshift `v = v ^ (v >> k)` is folded in v's own home"
             " (2026-12-25)",
             "n222--a-self-xorshift-v--v--v--k-is-folded-in-vs-own-home-2026-12-25"),
            ('## N2.71 — register-resident `<read mode="word">` table scanner (#513, 2026-12-31)',
             "n271--register-resident-read-modeword-table-scanner-513-2026-12-31"),
            ("## N2.76 — share loop-counter registers with disjoint nested `<let>`s"
             " (#553, 2027-01-02)",
             "n276--share-loop-counter-registers-with-disjoint-nested-lets-553-2027-01-02"),
        ]
        for heading, anchor in cases:
            with self.subTest(anchor=anchor):
                self.assertIn(anchor, heading_anchors(heading + "\n"))

    def test_repeated_headings_get_numeric_suffixes(self):
        anchors = heading_anchors("## Dup\n## Dup\n## Other\n## Dup\n```md\n## Dup\n```\n")
        self.assertEqual(anchors, {"dup", "dup-1", "dup-2", "other"})


class DocumentDiscoveryTests(unittest.TestCase):
    def test_document_paths_excludes_generated_and_pinned_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("docs/a.md", "docs/sub/b.md", "README.md",
                        ".agents/skills/x/SKILL.md", "build/c.md", "node_modules/d.md"):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("ok\n")
            self.assertEqual(document_paths(root), ["README.md", "docs/a.md", "docs/sub/b.md"])

    def test_repository_documents_include_every_markdown_document(self):
        repo = Path(__file__).resolve().parents[1]
        paths = repository_docs(repo)
        self.assertGreaterEqual(len(paths), 136)
        self.assertEqual(len(paths), len(set(paths)))
        excluded = (".agents/", "build/", "node_modules/")
        self.assertFalse([p for p in paths if p.startswith(excluded)])
        for sample in ("README.md", "docs/PERFORMANCE.md", "docs/AGENT_LANGUAGE_COMPARISON.md",
                       "docs/DOCUMENTATION_GUIDE.md", "docs/archive/STATUS_HISTORY.md"):
            self.assertIn(sample, paths)
        self.assertTrue(any(p.startswith("docs/M2_") for p in paths))
        self.assertTrue(any(p.startswith("benchmarks/") and p.endswith(".md") for p in paths))

    def test_repository_links_and_anchors_are_valid(self):
        repo = Path(__file__).resolve().parents[1]
        self.assertEqual(validate_repository(repo), [])


PLAY_PAGE = """<select id="kernel-demo">
            <option value="video" selected>video</option>
            <option value="basic">basic</option>
            <option value="math">math</option>
          </select>"""


class BootLabDemoCountTests(unittest.TestCase):
    def _root(self, tmp: str, play_html: str, readme: str, status: str) -> Path:
        root = Path(tmp)
        (root / "site").mkdir()
        (root / "docs").mkdir()
        (root / "site" / "play.html").write_text(play_html, encoding="utf-8")
        (root / "README.md").write_text(readme, encoding="utf-8")
        (root / "docs" / "STATUS.md").write_text(status, encoding="utf-8")
        return root

    def test_counts_only_the_demo_picker_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(
                tmp,
                PLAY_PAGE + '<select id="replay-speed"><option value="1">x</option></select>',
                "The public Boot Lab now has 3 demos.\n",
                "The public Boot Lab now has 3 demos, and more.\n")
            self.assertEqual(boot_lab_demo_count(root), 3)
            self.assertEqual(validate_boot_lab_demo_counts(root), [])

    def test_stale_claimed_count_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(
                tmp, PLAY_PAGE,
                "the Boot Lab now has 7 demos\n",
                "The public Boot Lab now has 3 demos, and more.\n")
            errors = validate_boot_lab_demo_counts(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("claimed 7 demos", errors[0])

    def test_missing_claim_or_picker_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, PLAY_PAGE, "no count here\n",
                              "The public Boot Lab now has 3 demos, and more.\n")
            errors = validate_boot_lab_demo_counts(root)
            self.assertEqual(len(errors), 1)
            self.assertIn("no Boot Lab demo count", errors[0])
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, '<select id="other"></select>',
                              "the Boot Lab now has 3 demos\n",
                              "The public Boot Lab now has 3 demos, and more.\n")
            self.assertEqual(len(validate_boot_lab_demo_counts(root)), 1)

    def test_repository_documentation_matches_the_site(self):
        repo = Path(__file__).resolve().parents[1]
        self.assertGreaterEqual(boot_lab_demo_count(repo), 1)
        self.assertEqual(validate_boot_lab_demo_counts(repo), [])


if __name__ == "__main__":
    unittest.main()
