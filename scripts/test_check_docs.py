"""Document link validator behavior; avoid false PASS on broken paths."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_docs import (boot_lab_demo_count, local_links, validate_boot_lab_demo_counts,
                        validate_file)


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
