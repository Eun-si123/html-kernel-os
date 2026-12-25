"""Regression tests for fail-open docs-only CI change classification."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scripts.ci_changed_files import (
    main, needs_heavy_validation, site_static_only, site_verification_only,
)


class ChangeScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "CI Test")
        (self.repo / "README.md").write_text("one\n", encoding="utf-8")
        (self.repo / "sample.py").write_text("print(1)\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args],
            stderr=subprocess.DEVNULL, text=True,
        ).strip()

    def commit(self, filename, content):
        p = self.repo / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "update")
        return self.git("rev-parse", "HEAD")

    def test_markdown_only_pr_and_push_skip_heavy(self):
        head = self.commit("docs/roadmap.md", "new document\n")
        self.assertFalse(needs_heavy_validation(
            "pull_request", self.base, head, "", self.repo))
        self.assertFalse(needs_heavy_validation(
            "push", "", head, self.base, self.repo))

    def test_mixed_markdown_and_code_still_runs(self):
        self.commit("README.md", "two\n")
        head = self.commit("sample.py", "print(2)\n")
        self.assertTrue(needs_heavy_validation(
            "pull_request", self.base, head, "", self.repo))

    def test_workflow_or_manual_or_unsupported_event_runs(self):
        head = self.commit(".github/workflows/ci.yml", "name: check\n")
        self.assertTrue(needs_heavy_validation(
            "pull_request", self.base, head, "", self.repo))
        self.assertTrue(needs_heavy_validation(
            "workflow_dispatch", self.base, head, "", self.repo))
        self.assertTrue(needs_heavy_validation(
            "schedule", self.base, head, "", self.repo))

    def test_missing_history_empty_and_untrusted_range_run(self):
        self.assertTrue(needs_heavy_validation(
            "pull_request", self.base, self.base, "", self.repo))
        self.assertTrue(needs_heavy_validation(
            "push", "", self.base, "0" * 40, self.repo))
        self.assertTrue(needs_heavy_validation(
            "pull_request", "not-a-commit", self.base, "", self.repo))

    def test_non_ancestor_push_fails_open(self):
        head = self.commit("README.md", "two\n")
        self.assertTrue(needs_heavy_validation(
            "push", "", self.base, head, self.repo))


    def test_existing_standards_lock_and_markdown_are_cheap(self):
        base = self.commit(".agents/standards-lock.json", '{"revision":"old"}\n')
        self.commit("AGENTS.md", "updated policy\n")
        head = self.commit(".agents/standards-lock.json", '{"revision":"new"}\n')
        self.assertFalse(needs_heavy_validation("pull_request", base, head, "", self.repo))
        self.assertFalse(needs_heavy_validation("push", "", head, base, self.repo))
        self.assertTrue(needs_heavy_validation("pull_request", self.base, head, "", self.repo))

    def test_lock_delete_or_checker_change_runs_heavy(self):
        base = self.commit(".agents/standards-lock.json", '{}\n')
        self.git("rm", ".agents/standards-lock.json")
        self.git("commit", "-qm", "remove lock")
        head = self.git("rev-parse", "HEAD")
        self.assertTrue(needs_heavy_validation("pull_request", base, head, "", self.repo))
        head = self.commit(".agents/check_standards.py", "print(1)\n")
        self.assertTrue(needs_heavy_validation("pull_request", base, head, "", self.repo))

    def test_other_json_and_mixed_lock_runtime_change_are_heavy(self):
        base = self.commit(".agents/standards-lock.json", '{}\n')
        self.commit(".agents/standards-lock.json", '{"updated":true}\n')
        head = self.commit("sample.py", "print(2)\n")
        self.assertTrue(needs_heavy_validation("pull_request", base, head, "", self.repo))
        head = self.commit("unrelated.json", '{}\n')
        self.assertTrue(needs_heavy_validation("pull_request", base, head, "", self.repo))

    def test_rename_source_to_markdown_and_back_is_heavy(self):
        self.git("mv", "sample.py", "sample.md")
        self.git("commit", "-qm", "rename source to markdown")
        head = self.git("rev-parse", "HEAD")
        self.assertTrue(needs_heavy_validation("pull_request", self.base, head, "", self.repo))
        self.git("mv", "sample.md", "sample.py")
        self.git("commit", "-qm", "rename markdown to source")
        self.assertTrue(needs_heavy_validation("push", "", self.git("rev-parse", "HEAD"), head, self.repo))

    def test_markdown_symlink_and_executable_mode_are_heavy(self):
        (self.repo / "pointer.md").symlink_to("sample.py")
        self.git("add", "pointer.md")
        self.git("commit", "-qm", "add symlink")
        head = self.git("rev-parse", "HEAD")
        self.assertTrue(needs_heavy_validation("pull_request", self.base, head, "", self.repo))
        self.git("update-index", "--chmod=+x", "README.md")
        self.git("commit", "-qm", "mark executable")
        self.assertTrue(needs_heavy_validation("pull_request", head, self.git("rev-parse", "HEAD"), "", self.repo))

    def test_divergent_pr_base_is_heavy(self):
        head = self.commit("README.md", "head\n")
        self.git("checkout", "--detach", self.base)
        other = self.commit("docs/other.md", "other branch\n")
        self.assertTrue(needs_heavy_validation("pull_request", other, head, "", self.repo))

    INDEX = "<html>\n<head>\n<meta charset=\"utf-8\">\n</head>\n<body>Hello</body>\n</html>\n"
    TAG = '<meta name="google-site-verification" content="SyntheticGoogleFixture_123456" />\n'

    def _tagged(self):
        return self.INDEX.replace("</head>", self.TAG + "</head>")

    def _site_base(self):
        return self.commit("site/index.html", self.INDEX)

    def _classified(self, base, head):
        return site_verification_only("pull_request", base, head, "", self.repo)

    def test_exact_metadata_add_or_replacement_is_fast_without_disabling_codeql(self):
        base = self._site_base()
        head = self.commit("site/index.html", self._tagged())
        self.assertTrue(self._classified(base, head))
        self.assertTrue(site_verification_only("push", "", head, base, self.repo))
        self.assertTrue(needs_heavy_validation("pull_request", base, head, "", self.repo))
        replacement = self._tagged().replace("123456", "654321")
        end = self.commit("site/index.html", replacement)
        self.assertTrue(self._classified(head, end))

    def test_other_homepage_edits_or_other_files_still_require_full(self):
        base = self._site_base()
        head = self.commit("site/index.html", self._tagged().replace("Hello", "Goodbye"))
        self.assertFalse(self._classified(base, head))
        head = self.commit("site/index.html", self._tagged())
        head = self.commit("sample.py", "print(2)\n")
        self.assertFalse(self._classified(base, head))

    def test_meta_in_body_comment_or_duplicate_is_not_fast(self):
        base = self._site_base()
        candidates = [
            self.INDEX.replace("<body>Hello", "<body>\n" + self.TAG + "Hello"),
            self.INDEX.replace("</head>", "<!--\n" + self.TAG + "-->\n</head>"),
            self.INDEX.replace("</head>", self.TAG * 2 + "</head>"),
            self._tagged().replace(" />", ' data-other="x" />'),
            self.INDEX.replace("</head>", '<script>\n' + self.TAG + '</script>\n</head>'),
            self.INDEX.replace("</head>", "<template>\n" + self.TAG + "</template>\n</head>"),
            self.INDEX.replace("</head>", "<title>\n" + self.TAG + "</title>\n</head>"),
            self.INDEX.replace("</body>", "<head>\n" + self.TAG + "</head>\n</body>"),
        ]
        for index in candidates:
            with self.subTest(index=index):
                self.git("checkout", "--detach", base)
                head = self.commit("site/index.html", index)
                self.assertFalse(self._classified(base, head))

    def test_tag_only_in_an_inert_or_non_document_head_is_not_fast(self):
        cases = [
            self.INDEX.replace("</head>", "<template>\nMARK</template>\n</head>"),
            self.INDEX.replace("</head>", "<title>\nMARK</title>\n</head>"),
            self.INDEX.replace("</body>", "<head>\nMARK</head>\n</body>"),
        ]
        for fixture in cases:
            with self.subTest(fixture=fixture):
                self.git("checkout", "--detach", self.base)
                base = self.commit("site/index.html", fixture.replace("MARK", ""))
                head = self.commit("site/index.html", fixture.replace("MARK", self.TAG))
                self.assertFalse(self._classified(base, head))

    def test_new_deleted_symlink_or_mode_changed_homepage_is_not_fast(self):
        base = self._site_base()
        tagged = self.commit("site/index.html", self._tagged())
        self.assertFalse(self._classified(self.base, tagged))
        self.assertFalse(self._classified(tagged, base))
        self.git("update-index", "--chmod=+x", "site/index.html")
        self.git("commit", "-qm", "mark executable")
        head = self.git("rev-parse", "HEAD")
        self.assertFalse(self._classified(base, head))
        p = self.repo / "site/index.html"
        p.unlink()
        p.symlink_to("../README.md")
        self.git("add", "site/index.html")
        self.git("commit", "-qm", "replace homepage with symlink")
        self.assertFalse(self._classified(base, self.git("rev-parse", "HEAD")))

    def test_missing_divergent_or_manually_selected_route_is_not_fast(self):
        base = self._site_base()
        head = self.commit("site/index.html", self._tagged())
        self.assertFalse(self._classified("0" * 40, head))
        self.assertFalse(site_verification_only("workflow_dispatch", base, head, "", self.repo))
        self.git("checkout", "--detach", base)
        other = self.commit("README.md", "a different branch\n")
        self.assertFalse(self._classified(other, head))

    def test_workflow_outputs_preserve_security_flag_and_select_narrow_site_lane(self):
        base = self._site_base()
        head = self.commit("site/index.html", self._tagged())
        out = Path(self.temp.name) / "outputs.txt"
        env = {"GITHUB_OUTPUT": str(out), "GITHUB_EVENT_NAME": "pull_request",
               "PR_BASE_SHA": base, "PR_HEAD_SHA": head}
        with patch.dict(os.environ, env), patch.object(Path, "cwd", return_value=self.repo):
            main()
        self.assertEqual(out.read_text(), "heavy=true\nvalidation_lane=site-verification\n")


    def _static(self, base, head):
        return site_static_only("pull_request", base, head, "", self.repo)

    def test_site_only_changes_are_static_site(self):
        base = self._site_base()
        head = self.commit("site/play.css", ".panel { color: red; }\n")
        self.assertTrue(self._static(base, head))
        self.assertTrue(site_static_only("push", "", head, base, self.repo))
        self.assertTrue(needs_heavy_validation("pull_request", base, head, "", self.repo))
        self.assertFalse(site_verification_only("pull_request", base, head, "", self.repo))
        head = self.commit("site/live/extra.mjs", "export const x = 1;\n")
        self.assertTrue(self._static(base, head))

    def test_site_static_accepts_deletion_and_addition_only_under_site(self):
        base = self._site_base()
        self.git("rm", "site/index.html")
        self.git("commit", "-qm", "remove site index")
        removed = self.git("rev-parse", "HEAD")
        self.assertTrue(self._static(base, removed))
        added = self.commit("site/new/page.html", "<html></html>\n")
        self.assertTrue(self._static(removed, added))

    def test_site_static_rejects_code_or_mixed_changes(self):
        base = self._site_base()
        head = self.commit("sample.py", "print(2)\n")
        self.assertFalse(self._static(base, head))
        head = self.commit("site/play.css", ".panel { color: blue; }\n")
        self.assertFalse(self._static(base, head))
        head = self.commit("docs/note.md", "note\n")
        self.assertFalse(self._static(base, head))

    def test_site_static_rejects_mode_or_symlink_change(self):
        base = self._site_base()
        self.git("update-index", "--chmod=+x", "site/index.html")
        self.git("commit", "-qm", "mark executable")
        self.assertFalse(self._static(base, self.git("rev-parse", "HEAD")))
        self.git("checkout", "--detach", "-f", base)
        p = self.repo / "site" / "pointer.css"
        p.symlink_to("../README.md")
        self.git("add", "site/pointer.css")
        self.git("commit", "-qm", "add site symlink")
        self.assertFalse(self._static(base, self.git("rev-parse", "HEAD")))

    def test_site_static_rejects_unproven_or_empty_ranges(self):
        base = self._site_base()
        self.assertFalse(site_static_only("pull_request", base, base, "", self.repo))
        self.assertFalse(site_static_only("pull_request", "not-a-commit", base, "", self.repo))
        self.assertFalse(site_static_only("workflow_dispatch", base, base, "", self.repo))

    def test_workflow_outputs_select_static_site_lane(self):
        base = self._site_base()
        head = self.commit("site/play.css", ".panel { color: red; }\n")
        out = Path(self.temp.name) / "static-outputs.txt"
        env = {"GITHUB_OUTPUT": str(out), "GITHUB_EVENT_NAME": "pull_request",
               "PR_BASE_SHA": base, "PR_HEAD_SHA": head}
        with patch.dict(os.environ, env), patch.object(Path, "cwd", return_value=self.repo):
            main()
        self.assertEqual(out.read_text(), "heavy=true\nvalidation_lane=site-static\n")


if __name__ == "__main__":
    unittest.main()
