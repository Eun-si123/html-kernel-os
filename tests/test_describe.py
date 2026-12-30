"""`describe` must publish only real tag aliases and match the parser.

`htmlk_check.py --describe` (text and JSON) tells people and coding agents
which spellings exist. An alias listed there has to be a drop-in spelling of
its target; `<for>` is not one — it is its own loop tag (`name`/`from`/`to`)
that lowers to the same analysis as `<repeat times=...>`.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from compiler import diagnostics  # noqa: E402
from compiler.diagnostics import describe  # noqa: E402
from compiler.language import parse  # noqa: E402

CHECK = ROOT / "scripts/htmlk_check.py"

FOR_LOOP = ('<program><main><for name="i" from="1" to="3">'
            '<print value="i"/></for><halt/></main></program>')
REPEAT_LOOP = ('<program><main><repeat times="3">'
               '<print value="1"/></repeat><halt/></main></program>')


def run_check(*args: str):
    return subprocess.run([sys.executable, str(CHECK), *args], cwd=ROOT,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=30)


class DescribeAliasTests(unittest.TestCase):
    def test_describe_does_not_call_for_an_alias_of_repeat(self):
        schema = describe()
        self.assertNotIn("for", schema["tag_aliases"])
        self.assertEqual(schema["tag_aliases"],
                         {"elif": "elseif", "main": "onboot",
                          "program": "kernel"})
        # `<for>` stays in the tag table with its own required attributes.
        self.assertIn("for", schema["tags"])
        self.assertEqual(schema["tags"]["for"]["required_attributes"],
                         ["from", "name", "to"])
        self.assertEqual(schema["tags"]["repeat"]["required_attributes"],
                         ["times"])

    def test_text_and_json_describe_agree(self):
        text = run_check("--describe")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertNotIn("<for>=<repeat>", text.stdout)
        self.assertIn("Alias spellings: <elif>=<elseif>, <main>=<onboot>, "
                      "<program>=<kernel>", text.stdout)
        document = run_check("--describe", "--json")
        self.assertEqual(document.returncode, 0, document.stderr)
        self.assertEqual(json.loads(document.stdout)["tag_aliases"],
                         {"elif": "elseif", "main": "onboot",
                          "program": "kernel"})

    def test_every_listed_alias_is_accepted_as_its_target(self):
        for alias, target in describe()["tag_aliases"].items():
            with self.subTest(alias=alias, target=target):
                if target == "elseif":
                    source = ('<program><main><let name="n" value="2"/>'
                              '<if test="n == 1"><print value="1"/></if>'
                              '<elif test="n == 2"><print value="2"/></elif>'
                              '<else><print value="3"/></else>'
                              '<halt/></main></program>')
                    self.assertTrue(diagnostics.check(
                        source, target="linux", file="alias.html")["ok"])
                else:
                    # <program> and <main> are the native spellings of
                    # <kernel> and <onboot>; the canonical pair compiles where
                    # the alias pair does.
                    alias_source = ('<program><main><print value="1"/>'
                                    '<halt/></main></program>')
                    canonical_source = ('<kernel><onboot><print value="1"/>'
                                        '<halt/></onboot></kernel>')
                    for source in (alias_source, canonical_source):
                        self.assertTrue(diagnostics.check(
                            source, target="linux",
                            file="alias.html")["ok"])
                    self.assertEqual(
                        parse(alias_source).statements[0].tag,
                        parse(canonical_source).statements[0].tag)

    def test_text_describe_states_print_inside_function_is_bytes_only(self):
        text = run_check("--describe")
        self.assertEqual(text.returncode, 0, text.stderr)
        print_lines = [line for line in text.stdout.splitlines()
                       if line.startswith("  <print> ")]
        self.assertEqual(len(print_lines), 1, text.stdout)
        line = print_lines[0]
        self.assertIn("inside <function> only bytes", line)
        self.assertIn('<print value="buf" length="n"/>', line)
        self.assertIn("text/numeric <print> belong in <main>/<onboot>", line)
        # The same boundary is published structurally in the JSON schema.
        schema = describe()
        self.assertEqual(schema["capabilities"]["print"]["inside_function_forms"],
                         ["bytes"])
        document = run_check("--describe", "--json")
        self.assertEqual(document.returncode, 0, document.stderr)
        self.assertEqual(
            json.loads(document.stdout)["capabilities"]["print"]
            ["inside_function_forms"], ["bytes"])
        # The described rule matches the compiler: numeric <print> is refused
        # inside <function>, while the bytes form the line names is accepted.
        refused = diagnostics.check(
            '<program><function name="f" params="x:u64" returns="u64">'
            '<print value="x"/><return value="x"/></function>'
            '<main><print value="f(1)"/></main></program>',
            target="linux", file="print.html")
        self.assertFalse(refused["ok"])
        self.assertIn("inside a <function>", refused["diagnostics"][0]["message"])
        accepted = diagnostics.check(
            '<program><function name="f" params="s:bytes" returns="u64">'
            '<print value="s" length="1"/><return value="1"/></function>'
            '<main><let name="s" type="bytes" length="4" text="hi"/>'
            '<print value="f(s)"/></main></program>',
            target="linux", file="print.html")
        self.assertTrue(accepted["ok"], accepted["diagnostics"])

    def test_for_is_a_distinct_loop_tag_not_a_repeat_alias(self):
        # <for> requires name/from/to and refuses <repeat>'s times= attribute.
        rejected = diagnostics.check(
            '<program><main><for times="3"><print value="1"/></for>'
            '<halt/></main></program>', target="linux", file="for.html")
        self.assertFalse(rejected["ok"])
        diagnostic = rejected["diagnostics"][0]
        self.assertEqual(diagnostic["code"], "HK102_ATTRS")
        self.assertIn("unknown=['times']", diagnostic["message"])
        self.assertIn("missing=['from', 'name', 'to']", diagnostic["message"])

        # Both loop forms still compile, and each keeps its own spelling.
        for source, source_tag in ((FOR_LOOP, "for"), (REPEAT_LOOP, "repeat")):
            with self.subTest(source_tag=source_tag):
                checked = diagnostics.check(source, target="linux",
                                            file="loop.html")
                self.assertTrue(checked["ok"], checked)
                loop = parse(source).statements[0]
                self.assertEqual(loop.tag, "repeat")
                self.assertEqual(loop.source_tag, source_tag)
                self.assertIn("<%s " % source_tag, source)

        # <repeat> refuses <for>'s range attributes.
        rejected_repeat = diagnostics.check(
            '<program><main><repeat name="i" from="1" to="3">'
            '<print value="1"/></repeat><halt/></main></program>',
            target="linux", file="repeat.html")
        self.assertFalse(rejected_repeat["ok"])
        self.assertIn("invalid attributes on <repeat>",
                      rejected_repeat["diagnostics"][0]["message"])
        self.assertEqual(parse(FOR_LOOP).statements[0].attrs["from"], "1")


if __name__ == "__main__":
    unittest.main()
