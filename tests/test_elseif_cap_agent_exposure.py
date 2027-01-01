"""The <elseif> clause cap is published to agents, not only raised on error (#557 follow-up)."""
from __future__ import annotations
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics  # noqa: E402
from compiler.language import MAX_ELSEIF_CLAUSES  # noqa: E402
from scripts import build_llms_txt  # noqa: E402
from scripts import htmlk_explain  # noqa: E402


class ElseifCapAgentExposureTests(unittest.TestCase):
    def test_describe_and_brief_publish_the_chain_clause_cap(self):
        chains = diagnostics.describe()["capabilities"]["branch_chains"]
        self.assertEqual(chains["max_clauses"], MAX_ELSEIF_CLAUSES)
        self.assertEqual(chains["max_clauses"], 4096)
        self.assertEqual(chains["max_clauses_code"], "HK301_BOUNDS")
        self.assertEqual(diagnostics.brief()["capabilities"]["branch_chains"], chains)

    def test_describe_notes_and_rendered_brief_state_the_cap(self):
        notes = [n for n in diagnostics.describe()["notes"] if "branch chain" in n]
        self.assertEqual(len(notes), 1)
        self.assertIn("4096", notes[0])
        self.assertIn("HK301_BOUNDS", notes[0])
        rendered = diagnostics.render_brief(diagnostics.brief())
        lines = [line for line in rendered.splitlines() if "branch chain" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("4096", lines[0])
        self.assertIn("HK301_BOUNDS", lines[0])

    def test_llms_txt_and_its_committed_copy_state_the_cap(self):
        summary = build_llms_txt.render()
        self.assertIn(f"at most {MAX_ELSEIF_CLAUSES} clauses", summary)
        self.assertIn("HK301_BOUNDS", summary.split("- Branch chains:", 1)[1].splitlines()[0])
        committed = (ROOT / "site" / "llms.txt").read_text(encoding="utf-8")
        self.assertEqual(committed, summary)

    def test_explain_catalog_names_the_chain_cap_as_an_hk301_cause(self):
        document = htmlk_explain.explain_document(htmlk_explain.resolve("HK301_BOUNDS"))
        causes = " ".join(document["explain"]["causes"])
        self.assertIn("elseif", causes)
        self.assertIn(str(MAX_ELSEIF_CLAUSES), causes)
        # The chain-specific remedy stays with its own cause; the shared fix is general.
        self.assertIn("<switch>", causes)
        self.assertIn("functions", causes)
        self.assertNotIn("elseif", document["explain"]["fix"])


if __name__ == "__main__":
    unittest.main()
