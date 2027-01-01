"""Regression tests for two findings in the N2.69 post-#492 audit (2026-12-31).

1. ``numeric_types.check_untimed_user`` called ``ir.lower_program`` outside
   ``deep_recursion``, so a 340-branch <elseif> chain on the untimed Ring3 path
   (the browser /live/ worker and ``build_boot.py --user-untimed-bounded``)
   escaped as a raw ``RecursionError`` instead of compiling or returning one
   located HK301 diagnostic. It is now decorated like every compiler entry
   point.

2. The parser's ``_chain_tail`` re-walked the whole <elseif> chain for every
   clause (O(n^2)): 20,000 clauses took ~30 s to parse and 40,000 ~155 s to
   compile. It now resumes from a memoised chain tail, so long chains parse in
   linear time with the same AST, generated C and diagnostics.

3. The chain is capped at 4,096 clauses (the Linux <switch> case ceiling,
   MAX_ELSEIF_CLAUSES): every clause lowers to one nested <if>/<else>, so a
   10,000-clause source used to pass compile_html in 14 s / ~840 MB RSS while
   ir.lower rejected it after 8.9 s. Both paths now refuse 4,097+ clauses at
   parse time with the same located HK301 diagnostic (F1, 2027-01-02).

No generated C is compiled or executed here: these tests only drive the Python
frontend (parse, lower, diagnostics) and run anywhere.
"""
from __future__ import annotations

import sys
import time
import unittest

from compiler import diagnostics, language, numeric_types
from compiler.htmlk import compile_html
from compiler.language import CompileError, Node


def elseif_program(count: int, *, inner: bool = True) -> str:
    """Untimed-user program whose only branch is a ``count``-clause <elseif> chain."""
    head = (f'<program><main><let name="x" value="{count - 1}"/>'
            f'<if test="x == 0"><print>zero</print>')
    clauses = "".join(f'<elseif test="x == {i}"><print value="x"/></elseif>'
                      for i in range(1, count))
    if inner:
        return head + clauses + '</if><print>end</print><halt/></main></program>'
    return (head + '</if>' + clauses
            + '<print>end</print><halt/></main></program>')


def linux_chain_program(count: int) -> str:
    """Linux program with a flat ``count``-clause <elseif> chain (8 MiB target)."""
    return ('<program><main><let name="x" value="0"/><if test="x == 0"><print>zero</print></if>'
            + "".join(f'<elseif test="x == {i}"><print value="x"/></elseif>'
                      for i in range(1, count))
            + '<print>end</print></main></program>')


def nested_program(count: int) -> str:
    """The same ``count``-clause decision written as hand-nested <if>/<else>."""
    inner = (f'<if test="x == {count - 1}"><print value="x"/>'
             '<else><print>end</print></else></if>')
    for i in range(count - 2, 0, -1):
        inner = f'<if test="x == {i}"><print value="x"/><else>{inner}</else></if>'
    return ('<program><main><let name="x" value="0"/>'
            f'<if test="x == 0"><print>zero</print><else>{inner}</else></if>'
            '</main></program>')


def chain_tail(root: Node) -> tuple[int, Node]:
    """Count clauses in the lowered chain below ``root`` and return its leaf."""
    count = 1
    node = root
    while (node.tag == "if" and node.children and
           node.children[-1].tag == "else" and node.children[-1].desugared and
           len(node.children[-1].children) == 1 and
           node.children[-1].children[0].tag == "if"):
        node = node.children[-1].children[0]
        count += 1
    return count, node


class UntimedDeepRecursionTests(unittest.TestCase):
    def test_untimed_check_accepts_340_branch_chains_without_recursion_error(self):
        # Before the fix: 320 passed and 340 raised a raw RecursionError.
        limit_before = sys.getrecursionlimit()
        for count in (320, 340, 400):
            for inner in (True, False):
                with self.subTest(count=count, inner=inner):
                    source = elseif_program(count, inner=inner)
                    timed, _ = diagnostics.check_with_c(
                        source, target="user", file="t.html")
                    self.assertTrue(timed["ok"], timed["diagnostics"])
                    untimed, _ = diagnostics.check_with_c(
                        source, target="user", file="t.html", untimed=True)
                    self.assertTrue(untimed["ok"], untimed["diagnostics"])
                    # Direct entry point, as build_boot.py --user-untimed-bounded calls it.
                    numeric_types.check_untimed_user(source)
                    self.assertEqual(sys.getrecursionlimit(), limit_before)

    def test_untimed_check_returns_hk301_instead_of_recursion_error(self):
        old = numeric_types.COMPILER_RECURSION_LIMIT
        numeric_types.COMPILER_RECURSION_LIMIT = 1200
        limit_before = sys.getrecursionlimit()
        try:
            source = elseif_program(400)
            # The timed path still compiles this chain under the same lowered limit;
            # only the untimed path (direct ir.lower_program call) hit the limit.
            timed, _ = diagnostics.check_with_c(source, target="user", file="t.html")
            self.assertTrue(timed["ok"], timed["diagnostics"])
            result, emitted_c = diagnostics.check_with_c(
                source, target="user", file="t.html", untimed=True)
            self.assertIsNone(emitted_c)
            self.assertFalse(result["ok"])
            self.assertEqual(len(result["diagnostics"]), 1)
            diagnostic = result["diagnostics"][0]
            self.assertEqual(diagnostic["code"], "HK301_BOUNDS")
            self.assertIn("nests too deeply for the compiler", diagnostic["message"])
            self.assertEqual((diagnostic["line"], diagnostic["column"]), (1, 1))
            with self.assertRaisesRegex(CompileError, "nests too deeply for the compiler"):
                numeric_types.check_untimed_user(source)
            self.assertEqual(sys.getrecursionlimit(), limit_before)
        finally:
            numeric_types.COMPILER_RECURSION_LIMIT = old


class ElseifChainTailTests(unittest.TestCase):
    def test_long_elseif_chain_parses_in_linear_time(self):
        # Quadratic before: 5,000 clauses ~1.9 s, 10,000 ~7.2 s, 20,000 ~30 s
        # (~4x per doubling). 4,096 clauses is the largest chain the parser
        # accepts (the cap test below covers 4,097+).
        counts = (1_024, 4_096)
        sources = {count: linux_chain_program(count) for count in counts}
        best = {count: float("inf") for count in counts}
        programs: dict[int, Node] = {}
        # Interleaved best-of-three CPU time: process_time ignores host
        # contention and each round shares the same throttling window, so the
        # ratio reflects algorithmic scaling rather than runner load.
        for _ in range(3):
            for count in counts:
                started = time.process_time()
                program = language.parse(sources[count], target="linux")
                elapsed = time.process_time() - started
                best[count] = min(best[count], elapsed)
                programs[count] = program
        for count, budget in ((1_024, 1.0), (4_096, 2.0)):
            self.assertLess(best[count], budget,
                            f"{count} clauses took {best[count]:.2f}s CPU")
            program = programs[count]
            self.assertEqual(program.statements[0].tag, "let")
            clauses, leaf = chain_tail(program.statements[1])
            self.assertEqual(clauses, count)
            self.assertEqual(leaf.source_tag, "elseif")
            self.assertEqual(leaf.attrs["test"], f"x == {count - 1}")
            self.assertEqual([child.tag for child in leaf.children], ["print"])
        # 4x the clauses must cost linear ~4x, not the ~16x of a quadratic
        # re-walk (which the old absolute budgets alone would have passed).
        self.assertLess(best[4_096], best[1_024] * 8,
                        f"4,096 clauses took {best[4_096]:.3f}s CPU vs "
                        f"{best[1_024]:.3f}s at 1,024; expected linear scaling")

    def test_runaway_chain_is_a_located_error_quickly(self):
        # 20,000 clauses (~1.0 MiB): used to spend ~30 s before the located
        # CompileError; the error is now the 4,096-clause cap, located at the
        # first clause over the limit and still carrying the deep-nesting code.
        source = linux_chain_program(20_000)
        started = time.perf_counter()
        with self.assertRaisesRegex(
                CompileError,
                r"an <elseif> chain supports at most 4096 clauses.*"
                r"nests too deeply for the compiler"):
            language.parse(source, target="linux")
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 5.0, f"20,000 clauses took {elapsed:.2f}s")

    def test_flat_inner_and_nested_chains_keep_exact_semantics(self):
        # Flat sibling chain, inner <elseif> chain and hand-nested <if>/<else>
        # must lower to byte-identical C.
        flat = linux_chain_program(16).replace('<print>end</print></main>',
                                               '<else><print>end</print></else></main>')
        inner = ('<program><main><let name="x" value="0"/><if test="x == 0"><print>zero</print>'
                 + "".join(f'<elseif test="x == {i}"><print value="x"/></elseif>'
                           for i in range(1, 16))
                 + '<else><print>end</print></else></if></main></program>')
        nested = nested_program(16)
        flat_c = compile_html(flat, target="linux")
        self.assertEqual(compile_html(inner, target="linux"), flat_c)
        self.assertEqual(compile_html(nested, target="linux"), flat_c)

    def test_mid_size_inner_chain_keeps_its_clause_count_and_tags(self):
        for count in (50, 300):
            source = ('<program><main><let name="x" value="0"/><if test="x == 0"><print>zero</print>'
                      + "".join(f'<elseif test="x == {i}"><print value="x"/></elseif>'
                                for i in range(1, count))
                      + '<else><print>end</print></else></if></main></program>')
            program = language.parse(source, target="linux")
            clauses, leaf = chain_tail(program.statements[1])
            self.assertEqual(clauses, count)
            self.assertEqual(leaf.source_tag, "elseif")
            self.assertEqual(leaf.attrs["test"], f"x == {count - 1}")
            # <else> closing the chain stays the final child of the innermost <if>.
            self.assertEqual([child.source_tag for child in leaf.children],
                             ["print", "else"])

    def test_chain_placement_errors_are_unchanged(self):
        rejections = [
            ('<program><main><if test="true"><print>a</print></if>'
             '<elseif test="false"><print value="1"/></elseif>'
             '<else><print>b</print></else>'
             '<elseif test="true"><print value="2"/></elseif></main></program>',
             r"an <elseif> cannot follow a final <else>"),
            ('<program><main><if test="true"><print>a</print>'
             '<elseif test="false"><print value="1"/></elseif>'
             '<elseif test="false"><print value="2"/></elseif></if>'
             '<elseif test="true"><print value="3"/></elseif></main></program>',
             r"do not mix <elseif>/<else> written inside <if> "
             r"with a sibling <elseif>/<else> after </if>"),
            ('<program><main><if test="true"><print>a</print></if>'
             '<else><print>b</print></else><else><print>c</print></else></main></program>',
             r"already ends with <else>"),
            ('<program><main><let name="x" value="0"/><switch expr="x">'
             '<case value="1"><print value="1"/></case></switch>'
             '<elseif test="true"><print value="2"/></elseif></main></program>',
             r"an <elseif> cannot continue a <switch>"),
        ]
        for source, reason in rejections:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(CompileError, reason):
                    language.parse(source, target="linux")


if __name__ == "__main__":
    unittest.main()
