"""The HTMLK GBNF grammar: generated, not hand-edited, and provably permissive.

What these tests guard:

  * the committed `agent-evals/comparison/htmlk.gbnf` is exactly what the
    generator produces from the compiler's own tables (no silent drift);
  * the matcher really decides membership (it is the oracle, so it needs its
    own regression cases, including a nullable rule in the middle of a sequence,
    which a naive Earley implementation gets wrong);
  * every reference program used by the comparison harness is inside the
    grammar, so a constrained run is not starved of solutions;
  * the grammar accepts real repository programs of the shape it targets;
  * the shapes that failed in the recorded runs are refused.

The grammar is not a language definition: it cannot type check and it cannot
count. It also deliberately leaves out `<print>text</print>` console output
(see `PROFILE_NOTE`), so the corpus assertion covers documents that print
values only.
"""
from pathlib import Path
import importlib.util
import re
import os
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import gbnf_match  # noqa: E402

GRAMMAR_FILE = ROOT / "agent-evals" / "comparison" / "htmlk.gbnf"
REFERENCE = ROOT / "agent-evals" / "comparison" / "reference" / "htmlk"

# Two things a generating model does not need and this grammar leaves out, both
# recorded in docs/AGENT_LANGUAGE_COMPARISON.md:
#   * <!-- comments -->: with a comment alternative inside the whitespace rule,
#     llama.cpp b13171 stopped filtering tokens for this model;
#   * nothing else. Text print and value print both compile and are both accepted.
PROFILE_NOTE = "The grammar's whitespace rule accepts spaces, tabs and newlines only: comments are outside it."

COMMENT = re.compile(r"<!--.*?-->", re.S)


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_htmlk_gbnf",
                                                  ROOT / "scripts" / "build_htmlk_gbnf.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _grammar() -> gbnf_match.Grammar:
    return gbnf_match.Grammar(GRAMMAR_FILE.read_text(encoding="utf-8"))


def _fenced(text: str) -> str:
    return "```html\n" + text + "\n```"


def _document_files() -> list[Path]:
    files = []
    for path in sorted((ROOT / "examples").rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        stripped = text.split("-->")[-1].lstrip() if text.lstrip().startswith("<!--") else text.lstrip()
        if stripped.startswith(("<program", "<kernel")):
            files.append(path)
    return files


class Generated(unittest.TestCase):
    def test_committed_file_is_the_generator_output(self):
        self.assertEqual(GRAMMAR_FILE.read_text(encoding="utf-8"),
                         _load_builder().generate(),
                         "htmlk.gbnf drifted from scripts/build_htmlk_gbnf.py")

    def test_root_rule_is_the_document_not_a_tag(self):
        grammar = _grammar()
        self.assertEqual(grammar.root, "root")

    def test_every_tag_in_the_grammar_came_from_the_compiler(self):
        sys.path.insert(0, str(ROOT))
        from compiler.diagnostics import describe
        tags = set(describe()["tags"]) | {"import"}
        text = GRAMMAR_FILE.read_text(encoding="utf-8")
        for tag in tags:
            with self.subTest(tag=tag):
                self.assertIn(f'el-{tag} ::=', text)
        for invented in ("div", "script", "body", "func"):
            self.assertNotIn(f'el-{invented} ::=', text)


class MatcherOracle(unittest.TestCase):
    """The matcher decides; it needs its own falsification cases."""

    def test_accepts_and_rejects_a_small_language(self):
        grammar = gbnf_match.Grammar('root ::= "<a>" ([0-9]+)? "</a>"\n')
        self.assertTrue(grammar.accepts("<a>123</a>"))
        self.assertTrue(grammar.accepts("<a></a>"))
        self.assertFalse(grammar.accepts("<a>x</a>"))
        self.assertFalse(grammar.accepts("<b></b>"))
        self.assertFalse(grammar.accepts("<a>1</a> "))

    def test_nullable_rule_in_the_middle_of_a_sequence(self):
        # The regression case: `ws` can be empty, and a parent that appears
        # after `ws` was already recognised still has to advance.
        grammar = gbnf_match.Grammar(
            'root ::= ws item ws\nws ::= [ \\t\\n]*\nitem ::= "<x" ( ws attr )* "/>"\n'
            'attr ::= ws "v" ws "=" ws "\\"" [0-9]+ "\\""\n')
        self.assertTrue(grammar.accepts("<x/>"))
        self.assertTrue(grammar.accepts('  <x v="1"/>'))
        self.assertTrue(grammar.accepts('<x v="1" v="22"/>  '))
        self.assertFalse(grammar.accepts('<x v="1" v="22"/>x'))

    def test_trailing_whitespace_is_not_implied(self):
        grammar = gbnf_match.Grammar('root ::= "<a>" ws "</a>"\nws ::= [ \\n]*\n')
        self.assertTrue(grammar.accepts("<a> </a>"))
        self.assertFalse(grammar.accepts("<a></a> "))

    def test_prefix_acceptance_matches_an_interrupted_decoder(self):
        grammar = _grammar()
        cut = '```html\n<program>\n  <main>\n    <print value="1'
        self.assertTrue(grammar.accepts_prefix(cut))
        self.assertFalse(grammar.accepts(cut))
        self.assertTrue(grammar.accepts_prefix(
            '```html\n<program>\n  <main>\n    <halt/>\n  </main>\n</program>\n```'))
        self.assertFalse(grammar.accepts_prefix('```html\n<html lang="en">'))

    def test_unknown_root_is_an_error(self):
        with self.assertRaises(gbnf_match.GrammarError):
            _grammar().accepts("<program></program>", root="no-such-rule")


class References(unittest.TestCase):
    def test_every_comparison_reference_is_inside_the_grammar(self):
        grammar = _grammar()
        files = sorted(REFERENCE.iterdir())
        self.assertEqual(len(files), 6)
        for path in files:
            with self.subTest(program=path.name):
                self.assertTrue(grammar.accepts("```html\n" + path.read_text(encoding="utf-8") + "```"))

    def test_references_are_also_documents_without_the_fence(self):
        grammar = _grammar()
        for path in sorted(REFERENCE.iterdir()):
            with self.subTest(program=path.name):
                self.assertTrue(grammar.accepts(path.read_text(encoding="utf-8").rstrip("\n"),
                                                root="document"))


class Corpus(unittest.TestCase):
    """Real programs of the targeted shape must not be refused."""

    def test_selected_documents_are_accepted(self):
        grammar = _grammar()
        sample = ["kernel.html", "array-kernel.html", "structs-kernel.html",
                  "switch-structs-kernel.html", "while-kernel.html",
                  "algorithms/fibonacci.html"]
        for name in sample:
            path = ROOT / "examples" / name
            with self.subTest(example=name):
                self.assertTrue(grammar.accepts(_fenced(
                    COMMENT.sub("", path.read_text(encoding="utf-8")))))

    @unittest.skipUnless(os.environ.get("HTMLK_GBNF_FULL_CORPUS"),
                         "set HTMLK_GBNF_FULL_CORPUS=1 for the whole examples tree")
    def test_every_document_in_the_examples_tree_is_accepted(self):
        grammar = _grammar()
        checked = 0
        for path in _document_files():
            checked += 1
            with self.subTest(example=str(path.relative_to(ROOT))):
                self.assertTrue(grammar.accepts(_fenced(COMMENT.sub("", path.read_text(encoding="utf-8")))))
        self.assertGreaterEqual(checked, 30)

    def test_function_fragments_use_the_fragment_root(self):
        grammar = _grammar()
        path = ROOT / "examples" / "libraries" / "math.html"
        self.assertTrue(grammar.accepts(COMMENT.sub("", path.read_text(encoding="utf-8")),
                                        root="fragment"))


class Refusals(unittest.TestCase):
    """The failures the recorded runs actually produced must be outside the language."""

    def setUp(self):
        self.grammar = _grammar()

    def assertRefused(self, source: str):
        self.assertFalse(self.grammar.accepts(_fenced(source)), source[:120])

    def test_c_like_body_is_refused(self):
        self.assertRefused("<program>\n<main>\nlet x = 1; for i in 0..7 { x = x + 1; }\n</main></program>")

    def test_several_numbers_in_one_print_are_refused(self):
        self.assertRefused('<program><main><print value="1 1 2 3 5"/><halt/></main></program>')

    def test_print_with_a_text_body_is_refused(self):
        self.assertRefused('<program><main><print value="0">0</print><halt/></main></program>')

    def test_let_cannot_declare_a_list(self):
        self.assertRefused('<program><main><let name="a" values="7, 3, 9"/><halt/></main></program>')

    def test_set_cannot_write_an_index(self):
        self.assertRefused('<program><main><array name="a" values="1"/><set name="a" index="0" value="2"/>'
                           '<halt/></main></program>')

    def test_a_number_is_not_a_condition(self):
        self.assertRefused('<program><main><if test="1"><halt/></if></main></program>')

    def test_unknown_tag_is_refused(self):
        self.assertRefused('<program><main><func name="f"/><halt/></main></program>')

    def test_mismatched_close_tag_is_refused(self):
        self.assertRefused("<program><main></onboot></program>")

    def test_a_comment_is_outside_the_grammar(self):
        # Recorded choice, not an accident: see PROFILE_NOTE.
        self.assertRefused("<program>\n<!-- note -->\n<main><halt/></main>\n</program>")

    def test_prose_around_the_block_is_refused(self):
        self.assertFalse(self.grammar.accepts(
            "Here is the program:\n```html\n<program><main><halt/></main></program>\n```"))
        self.assertFalse(self.grammar.accepts(
            "```html\n<program><main><halt/></main></program>\n```\nThat prints nothing."))

    def test_unfenced_program_is_refused(self):
        self.assertFalse(self.grammar.accepts("<program><main><halt/></main></program>"))

    def test_a_valid_program_is_still_accepted(self):
        # Control: the refusals above are not the matcher saying "no" to everything.
        self.assertTrue(self.grammar.accepts(_fenced(
            '<program>\n<main>\n<print value="1"/>\n<halt/>\n</main>\n</program>')))


if __name__ == "__main__":
    unittest.main()
