"""Source-context hints read the real element on lines touched by HTML comments.

What this proves
----------------
* ``_SourceContext.line_tag()`` skips HTML comments across line breaks, using
  the same rules as ``html.parser.HTMLParser``: a comment opened on an earlier
  line is still hidden on the diagnostic's line, so a tag spelled inside that
  comment (``<store .../> --> <let .../>``) does not pick a write-form or
  read-form undefined-variable hint for the real element beside it.
* Comments may contain ``<tag>`` text, quotes and ``>`` without ending early.
* A ``<!--`` inside a quoted attribute value is attribute text, not the start
  of a comment.
* Abruptly closed empty comments ``<!-->`` and ``<!--->`` end at once, as
  ``html.parser.HTMLParser`` and the HTMLK parser read them, so they do not
  hide the lines after them from the hint scan.
* A tag opened on an earlier line contributes nothing on the diagnostic line,
  so tag-like text inside a multi-line attribute value is not mistaken for
  the element written on that line.
* Existing single-line behavior is kept: a complete same-line comment is
  dropped, an unclosed ``<!--`` drops the rest of the line, and a literal
  ``-->`` outside a comment is left alone. Normal read and write hints are
  unchanged.
* The comment scan is a character walk, not an HTML-filter regex, so it has no
  CodeQL ``py/bad-tag-filter`` newline gap to begin with.

What this does NOT prove
------------------------
* No generated C is compiled or run: only the Python diagnostic hint path is
  driven here.
* No QEMU, browser or native backend behavior is involved (hints are
  presentation only).
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler.diagnostics import check  # noqa: E402
from compiler.hint_rules import _SourceContext, _line_without_comments  # noqa: E402


def diagnose(source: str) -> dict:
    report = check(source, target="linux", file="comment_hint.html")
    if report["ok"]:
        raise AssertionError("source was accepted: " + source)
    return report["diagnostics"][0]


class HintCommentContextTests(unittest.TestCase):
    """Hints name the real element when comments span lines or hold tag text."""

    def test_a_comment_tail_does_not_shadow_the_read_or_write_tag(self) -> None:
        # The comment opens on the previous line; its tail on the diagnostic's
        # line spells <store .../>, while the real element is a read <let>.
        read_case = diagnose(
            '<program>\n'
            '<let name="n" value="1"/>\n'
            '<!-- note\n'
            '<store name="x" value="1"/> --> <let name="a" value="nope"/>\n'
            '<print value="a"/>\n'
            '</program>')
        self.assertEqual(read_case["code"], "HK100_COMPILE")
        self.assertIn("undefined variable 'nope'", read_case["message"])
        self.assertIn('Declare it with <let name="nope" value="..."/> before use',
                      read_case["hint"])
        self.assertNotIn("Declare it first with", read_case["hint"])

        # Mirror direction: the comment tail spells <let .../>, while the real
        # element is a write <set>, which keeps the write-form hint.
        write_case = diagnose(
            '<program>\n'
            '<let name="n" value="1"/>\n'
            '<!-- note\n'
            '<let name="shadow" value="1"/> --> <set name="nope" value="1"/>\n'
            '<print value="n"/>\n'
            '</program>')
        self.assertEqual(write_case["code"], "HK100_COMPILE")
        self.assertIn("undefined variable 'nope'", write_case["message"])
        self.assertIn('Declare it first with <let name="nope" value="..."/>',
                      write_case["hint"])

    def test_a_multiline_comment_with_quotes_and_angles_is_skipped_whole(self) -> None:
        diagnostic = diagnose(
            '<program>\n'
            '<let name="n" value="1"/>\n'
            '<!-- "<set>" > \'a\' <case\n'
            '  <store name="x" value="1"/> --> '
            '<switch expr="n"><case value="1"><print value="nope"/></case></switch>\n'
            '</program>')
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertIn("undefined variable 'nope'", diagnostic["message"])
        self.assertIn('Declare it with <let name="nope" value="..."/> before use',
                      diagnostic["hint"])
        self.assertNotIn("Declare it first with", diagnostic["hint"])

    def test_a_comment_marker_in_a_quoted_attribute_stays_attribute_text(self) -> None:
        line = '<let name="a" value="<!--"/><set name="b" value="1"/>'
        self.assertEqual(_line_without_comments(line, 1), line)

        source = ('<let name="a" value="x > y"/>\n'
                  '<print value="a"/>')
        self.assertEqual(_line_without_comments(source, 1),
                         '<let name="a" value="x > y"/>')
        self.assertEqual(_line_without_comments(source, 2),
                         '<print value="a"/>')

    def test_a_comment_body_line_is_empty_and_its_close_line_keeps_later_tags(self) -> None:
        source = ('<program>\n'
                  '<!-- start <set>\n'
                  '<store name="x" value="1"/>\n'
                  '--> <let name="a" value="1"/>\n'
                  '</program>')
        self.assertEqual(_line_without_comments(source, 3), "")
        self.assertIsNone(_SourceContext(source=source, line=3).line_tag())
        self.assertEqual(_line_without_comments(source, 4),
                         ' <let name="a" value="1"/>')
        self.assertEqual(_SourceContext(source=source, line=4).line_tag(), "let")

    def test_same_line_comments_unclosed_comments_and_bare_arrows_keep_behavior(self) -> None:
        self.assertEqual(
            _line_without_comments(
                '<set name="x" value="1"/> <!-- <let> --> <case value="1">', 1),
            '<set name="x" value="1"/>  <case value="1">')
        self.assertEqual(
            _line_without_comments('<let name="a" value="1"/> <!-- <store', 1),
            '<let name="a" value="1"/> ')
        self.assertEqual(_line_without_comments('<print>a --></print>', 1),
                         '<print>a --></print>')

    def test_abrupt_empty_comments_close_before_later_lines(self) -> None:
        # <!--> (5 chars) and <!---> (6 chars) are empty comments whose -->
        # overlaps the opening <!--. HTMLParser and the HTMLK parser close
        # them at once, so they must not hide later lines from the scan.
        for marker in ("<!-->", "<!--->"):
            with self.subTest(marker=marker):
                source = ('<program>\n'
                          f'{marker}\n'
                          '<let name="a" value="1"/>\n'
                          '<set name="nope" value="1"/>\n'
                          '<print value="a"/>\n'
                          '</program>')
                self.assertEqual(_line_without_comments(source, 3),
                                 '<let name="a" value="1"/>')
                self.assertEqual(_SourceContext(source=source, line=4).line_tag(),
                                 "set")
                diagnostic = diagnose(source)
                self.assertEqual(diagnostic["code"], "HK100_COMPILE")
                self.assertIn("undefined variable 'nope'", diagnostic["message"])
                self.assertIn('Declare it first with <let name="nope" value="..."/>',
                              diagnostic["hint"])

                same_line = ('<program>\n'
                             f'{marker} <set name="nope" value="1"/>\n'
                             '<let name="a" value="1"/>\n'
                             '<print value="a"/>\n'
                             '</program>')
                self.assertEqual(_line_without_comments(same_line, 2),
                                 ' <set name="nope" value="1"/>')
                self.assertIn('Declare it first with <let name="nope" value="..."/>',
                              diagnose(same_line)["hint"])

                # A read element after the marker keeps the read-form hint.
                read_diagnostic = diagnose(
                    '<program>\n'
                    f'{marker}\n'
                    '<let name="a" value="nope"/>\n'
                    '<print value="a"/>\n'
                    '</program>')
                self.assertIn('Declare it with <let name="nope" value="..."/> before use',
                              read_diagnostic["hint"])
                self.assertNotIn("Declare it first with", read_diagnostic["hint"])

    def test_a_tag_from_an_earlier_line_does_not_name_the_diagnostic_line(self) -> None:
        # The quoted attribute value of the tag opened on line 2 continues on
        # line 3 and spells <store .../>. The real element on line 3 is a read
        # <let>, so the read-form hint must be chosen.
        source = ('<program>\n'
                  '<let name="bin" type="bytes" length="64" text="hello\n'
                  "<store name='x'/>\"/><let name=\"a\" value=\"nope\"/>\n"
                  '<print value="a"/>\n'
                  '</program>')
        self.assertEqual(_line_without_comments(source, 3),
                         '<let name="a" value="nope"/>')
        self.assertEqual(_SourceContext(source=source, line=3).line_tag(), "let")
        diagnostic = diagnose(source)
        self.assertEqual(diagnostic["code"], "HK100_COMPILE")
        self.assertEqual(diagnostic["line"], 3)
        self.assertIn("undefined variable 'nope'", diagnostic["message"])
        self.assertIn('Declare it with <let name="nope" value="..."/> before use',
                      diagnostic["hint"])
        self.assertNotIn("Declare it first with", diagnostic["hint"])

        # A continuation line with no element of its own names no tag.
        wrapped = '<let name="a"\n  value="<store>"/>'
        self.assertEqual(_line_without_comments(wrapped, 2), "")
        self.assertIsNone(_SourceContext(source=wrapped, line=2).line_tag())

    def test_normal_read_and_write_hints_are_unchanged(self) -> None:
        read_hint = diagnose(
            '<program>\n<let name="a" value="nope"/>\n<print value="a"/>\n</program>')
        self.assertIn('Declare it with <let name="nope" value="..."/> before use',
                      read_hint["hint"])
        self.assertNotIn("Declare it first with", read_hint["hint"])

        write_hint = diagnose(
            '<program>\n<set name="nope" value="1"/>\n<print>hi</print>\n</program>')
        self.assertIn('Declare it first with <let name="nope" value="..."/>',
                      write_hint["hint"])

        same_line = diagnose(
            '<program>\n<let name="n" value="1"/>\n'
            '<switch expr="n">\n<!-- <set> --> <case value="1"><print value="nope"/></case>\n'
            '</switch>\n</program>')
        self.assertIn('Declare it with <let name="nope" value="..."/> before use',
                      same_line["hint"])
        self.assertNotIn("Declare it first with", same_line["hint"])


if __name__ == "__main__":
    unittest.main()
