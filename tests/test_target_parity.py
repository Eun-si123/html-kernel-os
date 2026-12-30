"""M2-UX22: one HTML-shaped language, four targets — a tested parity matrix.

The repository compiles one checked language into four deliveries:

* **Linux** (``target="linux"``) — userspace C, stdout, ``int main(void)``;
* **Kernel** (``target="kernel"``) — freestanding C, port I/O, ``kernel_main``;
* **Ring3 HKEX** (``target="user"``) — the ``int 0x80`` register ABI image;
* **Browser /live/** — the *same* canonical Python front end inside Pyodide,
  then the bounded typed IR through ``site/live/x86.mjs`` to a real HKEX.

A matrix in ``docs/TARGET_PARITY.md`` claims what each target supports. A
hand-written claim drifts (LLVM deleted its own target feature matrix for
exactly that reason), so this test *drives the real front ends* for every cell
and fails when the document and the emitters disagree. "Not supported" is only
acceptable as a named, coded refusal — never a silent lowering.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import diagnostics, modules, native_x86  # noqa: E402
from compiler.htmlk import compile_html  # noqa: E402
from compiler.language import CompileError  # noqa: E402
from scripts import ir_export  # noqa: E402
from scripts.build_public_browser_compiler import COMPILER_FILES, build  # noqa: E402

PARITY_DOC = ROOT / 'docs/TARGET_PARITY.md'
WORKER = ROOT / 'site/live/compiler-worker.mjs'
EDITOR = ROOT / 'site/live/editor.mjs'
TARGETS = ('linux', 'kernel', 'ring3', 'browser')

#: feature -> target -> support state.
#: ``full``    — compiles and runs with no extra restriction on that target;
#: ``bounded`` — compiles, but a documented privilege bound can still refuse a
#:               program (Ring3/browser only: report budget, ASCII text);
#: ``none``    — refused with a named diagnostic code, never lowered;
#: ``ring3``   — accepted only where a Ring3 exit status exists.
MATRIX = {
    'int_types': dict.fromkeys(TARGETS, 'full'),
    'arithmetic': dict.fromkeys(TARGETS, 'full'),
    'bitwise': dict.fromkeys(TARGETS, 'full'),
    'logic': dict.fromkeys(TARGETS, 'full'),
    'branches': dict.fromkeys(TARGETS, 'full'),
    'branch_chain': dict.fromkeys(TARGETS, 'full'),
    # M2-UX21: a <switch> is lowered into the same if/else tree while parsing, so
    # every target — including the browser IR — carries it with no new node.
    'switch': dict.fromkeys(TARGETS, 'full'),
    'loops': dict.fromkeys(TARGETS, 'full'),
    'arrays': dict.fromkeys(TARGETS, 'full'),
    'functions': dict.fromkeys(TARGETS, 'full'),
    # M2-UX22 closed the last real language gap: the browser IR schema and
    # site/live/x86.mjs now carry struct declarations, field reads and writes.
    # M2-UX26 closed the last struct gap: == / != compare two values of one
    # declared struct type, and the IR lowers them to per-slot comparisons, so
    # the browser backend carries them with no new node.
    'structs': dict.fromkeys(TARGETS, 'full'),
    # M2-UX28 carries a whole struct value on every target: a struct return, a
    # by-value struct parameter, a whole copy of a variable, one array element or
    # a nested member, and one struct array. The typed IR names a block of slots,
    # so the direct machine code and the browser lower the same value the
    # generated C copies.
    'struct_values': dict.fromkeys(TARGETS, 'full'),
    'struct_equality': dict.fromkeys(TARGETS, 'full'),
    # M2-UX27: bool is one declared value type of its own on every target. The
    # C front end, the typed IR, the direct machine code and the browser all
    # carry one canonical 0/1 slot, so no target needs a second representation.
    'bool': dict.fromkeys(TARGETS, 'full'),
    # A module import is a pre-parse resolution step over real files. The
    # browser editor compiles one in-memory document and has no file system to
    # resolve, so it refuses the declaration instead of guessing (HK230_IMPORT).
    'modules': {'linux': 'full', 'kernel': 'full', 'ring3': 'full', 'browser': 'none'},
    # `htmlk bundle --library` is the other composition route: it rewrites an
    # application plus its library fragments into one self-contained document
    # before compiling, so reusable functions reach every target. The browser
    # workbench compiles one in-memory document of 1..SOURCE_LIMIT UTF-8 bytes
    # (site/live/editor.mjs), so the browser cell is bounded by that input size
    # rather than by a missing file system.
    'library_bundle': {'linux': 'full', 'kernel': 'full', 'ring3': 'full',
                       'browser': 'bounded'},
    'text_output': {'linux': 'full', 'kernel': 'full', 'ring3': 'bounded',
                    'browser': 'bounded'},
    'numeric_report': {'linux': 'full', 'kernel': 'full', 'ring3': 'bounded',
                       'browser': 'bounded'},
    # <halt code> is a Linux process exit status and a Ring3 exit status; the
    # kernel target has no such channel and refuses it (HK211_TARGET).
    'halt_code': {'linux': 'full', 'kernel': 'none', 'ring3': 'ring3',
                  'browser': 'ring3'},
    # <input> reads the Linux process's stdin/argv; the kernel and Ring3 targets
    # have no input channel and refuse it by name (HK211_TARGET).
    'input': {'linux': 'full', 'kernel': 'none', 'ring3': 'none',
              'browser': 'none'},
    # <read> fills a Linux bytes buffer from stdin; it is Linux-only for the
    # same reason and refused by name elsewhere (HK211_TARGET).
    'read': {'linux': 'full', 'kernel': 'none', 'ring3': 'none',
             'browser': 'none'},
    # bytes buffers are fixed-length Linux stack byte storage; the kernel, Ring3
    # and browser targets have no Linux output channel and refuse them by name.
    'bytes': {'linux': 'full', 'kernel': 'none', 'ring3': 'none',
              'browser': 'none'},
    # Bounded recursion (max_depth, 4 MiB shared stack budget, exit 68) is a
    # Linux-only feature; other targets refuse cycles and max_depth by name.
    'recursion': {'linux': 'full', 'kernel': 'none', 'ring3': 'none',
                  'browser': 'none'},
    'diagnostics': dict.fromkeys(TARGETS, 'full'),
}

DECLARATIONS = {
    'functions': ('<function name="twice" params="x:u64" returns="u64">'
                  '<return value="x * 2"/></function>'),
    'struct_equality': ('<struct name="Point"><field name="x" type="i64"/>'
                        '<field name="y" type="i64"/></struct>'),
    'bool': ('<struct name="Flag"><field name="on" type="bool"/></struct>'
             '<function name="big" params="v:u64" returns="bool">'
             '<return value="v &gt; 10"/></function>'),
    'struct_values': ('<struct name="Point"><field name="x" type="i64"/>'
                      '<field name="y" type="i64"/></struct>'
                      '<function name="make" params="x:i64,y:i64" returns="Point">'
                      '<let name="p" type="Point"/><set name="p.x" value="x"/>'
                      '<set name="p.y" value="y"/><return value="p"/></function>'
                      '<function name="sum2" params="p:Point" returns="i64">'
                      '<return value="p.x + p.y"/></function>'),
    'structs': ('<struct name="Point"><field name="x" type="i64"/>'
                '<field name="y" type="i64"/></struct>'
                '<function name="norm1" params="v:i64" returns="i64">'
                '<let name="p" type="Point"/><set name="p.x" value="v"/>'
                '<set name="p.y" value="i64(1)"/>'
                '<if test="p.x &lt; i64(0)"><return value="i64(0) - p.x + p.y"/></if>'
                '<return value="p.x + p.y"/></function>'),
    'recursion': ('<function name="fact" params="n:u64" returns="u64">'
                  '<if test="n &lt; 2"><return value="1"/></if>'
                  '<return value="n * fact(n - 1)"/></function>'),
}

BODIES = {
    'int_types': ('<let name="a" type="u32" value="u32(4294967295)"/>'
                  '<let name="b" type="i64" value="i64(-7)"/>'
                  '<print value="a"/><print value="b"/>'),
    'arithmetic': ('<print value="i64(-7) / i64(2)"/>'
                   '<print value="u64(7) % u64(3)"/>'
                   '<print value="i64(-3) * i64(4)"/>'),
    'bitwise': ('<print value="u64(6) &amp; u64(3)"/>'
                '<print value="u64(1) &lt;&lt; u64(5)"/>'
                '<print value="u64(255) &gt;&gt; u64(3)"/>'),
    'logic': ('<let name="a" value="1"/><let name="b" value="0"/>'
              '<if test="a == 1 and not (b == 1) or b == 2"><print value="7"/></if>'),
    'branches': ('<let name="n" value="2"/><if test="n == 1"><print value="11"/>'
                 '<else><print value="22"/></else></if>'),
    'branch_chain': ('<let name="n" value="2"/><if test="n == 1"><print value="11"/>'
                     '</if><elseif test="n == 2"><print value="22"/></elseif>'
                     '<elif test="n == 3"><print value="33"/></elif>'
                     '<else><print value="44"/></else>'),
    'switch': ('<let name="n" value="2"/><switch expr="n * 2">'
               '<case value="4"><print value="40"/></case>'
               '<case value="6"><print value="60"/></case>'
               '<default><print value="0"/></default></switch>'),
    'loops': ('<let name="n" type="u64" value="0"/><let name="acc" type="u64" value="0"/>'
              '<repeat times="3"><set name="acc" value="acc + 1"/></repeat>'
              '<for name="i" from="1" to="3"><set name="acc" value="acc + i"/></for>'
              '<while test="n &lt; 5" max="6"><set name="n" value="n + 1"/>'
              '<if test="n == 2"><continue/></if>'
              '<if test="n == 4"><break/></if></while>'
              '<print value="acc"/><print value="n"/>'),
    'arrays': ('<array name="xs" type="u64" length="3"/>'
               '<store name="xs" index="0" value="5"/>'
               '<store name="xs" index="1" value="9"/>'
               '<print value="xs[0] + xs[1]"/>'),
    'functions': '<print value="twice(21)"/>',
    'structs': ('<let name="p" type="Point"/><set name="p.x" value="i64(-7)"/>'
                '<set name="p.y" value="i64(3)"/>'
                '<print value="p.x * p.y"/><print value="norm1(i64(-5))"/>'),
    # A return, a by-value parameter, a whole copy, one array element and a
    # nested member read: one program every target compiles and runs.
    'struct_values': ('<let name="a" type="Point" value="make(i64(3), i64(4))"/>'
                      '<print value="sum2(a)"/>'
                      '<let name="b" type="Point" value="a"/>'
                      '<set name="b.x" value="i64(10)"/><print value="sum2(b)"/>'
                      '<array name="pts" type="Point" length="2"/>'
                      '<set name="pts[1]" value="b"/><print value="pts[1].y"/>'),
    'struct_equality': ('<let name="a" type="Point"/><let name="b" type="Point"/>'
                        '<let name="flag" type="u64" value="0"/>'
                        '<if test="a == b"><set name="flag" value="1"/></if>'
                        '<set name="b.x" value="i64(4)"/>'
                        '<if test="a != b"><set name="flag" value="2"/></if>'
                        '<print value="flag"/>'),
    'bool': ('<let name="f" type="Flag"/><set name="f.on" value="true"/>'
             '<let name="hit" type="bool" value="big(11)"/>'
             '<if test="hit and f.on"><print value="1"/></if>'
             '<if test="f.on == true"><print value="2"/></if>'),
    'text_output': '<print>bounded ascii text</print>',
    'numeric_report': '<print value="4294967296"/>',
    'input': '<input name="v" type="u64" arg="1"/><print value="v"/>',
    'read': ('<let name="buf" type="bytes" length="8"/>'
             '<let name="n" type="u64" value="0"/>'
             '<let name="done" type="bool" value="false"/>'
             '<read into="buf" count="n" mode="line" eof="done"/>'
             '<print value="n"/>'),
    'bytes': ('<let name="buf" type="bytes" length="8"/>'
              '<store name="buf" index="0" value="65"/>'
              '<print value="buf[0]"/>'
              '<print value="buf" length="1"/>'),
    'recursion': '<print value="fact(5)"/>',
}


def wrap(body: str, target: str, declarations: str = '') -> str:
    """One body, the entrypoint root that target requires.

    Every fixture ends with a text report and ``<halt/>`` so the Ring3/browser
    cells (which require a final unconditional report) are exercised by the very
    same source the kernel and Linux cells compile.
    """
    if target == 'kernel':
        return (f'<kernel arch="x86_64">{declarations}<onboot>{body}'
                '<print>ok</print><halt/></onboot></kernel>')
    return (f'<program>{declarations}<main>{body}'
            '<print>ok</print><halt/></main></program>')


def check(source: str, target: str, file: str = 'fixture.html') -> dict:
    return diagnostics.check(source, target=target, file=file)


def browser_source(feature: str) -> str:
    return wrap(BODIES[feature], 'user', DECLARATIONS.get(feature, ''))


def node_binary() -> str | None:
    candidate = os.environ.get('HTMLK_NODE') or 'node'
    return shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)


def compile_browser_hkex(source: str) -> bytes:
    """Run the shipped Node driver exactly as the Pages Worker lowers an image."""
    node = node_binary()
    if node is None:
        raise unittest.SkipTest('Node.js is required for the browser backend')
    document = ir_export.export_source(source)
    with tempfile.TemporaryDirectory() as directory:
        ir_path = Path(directory) / 'program.ir.json'
        out_path = Path(directory) / 'program.hke'
        ir_path.write_text(ir_export.to_json(document), encoding='utf-8')
        done = subprocess.run([node, str(ROOT / 'scripts/build_browser_hkex.mjs'),
                               '--ir', str(ir_path), '--out', str(out_path)],
                              cwd=ROOT, capture_output=True, text=True, timeout=120)
        if done.returncode != 0:
            raise AssertionError((done.stdout[-800:], done.stderr[-800:]))
        return out_path.read_bytes()


class MatrixDocumentTests(unittest.TestCase):
    """The document and this test carry one matrix; neither may drift."""

    ROW = re.compile(r'^\|\s*`?([a-z_]+)`?\s*\|(.+)\|\s*$')
    CELLS = {'full', 'bounded', 'none', 'ring3'}

    def documented(self) -> dict[str, dict[str, str]]:
        text = PARITY_DOC.read_text(encoding='utf-8')
        found: dict[str, dict[str, str]] = {}
        for line in text.splitlines():
            match = self.ROW.match(line.strip())
            if not match:
                continue
            cells = [cell.strip().strip('`') for cell in match.group(2).split('|')]
            if len(cells) != len(TARGETS) or not set(cells) <= self.CELLS:
                continue
            found[match.group(1)] = dict(zip(TARGETS, cells))
        return found

    def test_document_exists_and_covers_every_feature(self):
        self.assertTrue(PARITY_DOC.is_file(), 'docs/TARGET_PARITY.md is missing')
        self.assertEqual(set(self.documented()), set(MATRIX),
                         'the document and the test must list the same features')

    def test_document_cells_match_the_tested_matrix(self):
        documented = self.documented()
        for feature, cells in MATRIX.items():
            with self.subTest(feature=feature):
                self.assertEqual(documented.get(feature), cells)

    def test_the_document_names_its_targets_codes_and_this_test(self):
        text = PARITY_DOC.read_text(encoding='utf-8')
        for token in ('Linux', 'Kernel', 'Ring3', 'Browser', 'HKEX',
                      'tests/test_target_parity.py', 'HK230_IMPORT', 'HK211_TARGET',
                      'HK210_USER_TARGET', 'HK214_USER_TEXT', 'HK203_ARRAY_SCALAR'):
            self.assertIn(token, text)


class LanguageParityTests(unittest.TestCase):
    """Every cell is driven through the real front end for that target."""

    def test_supported_cells_compile_on_the_targets_that_claim_them(self):
        for feature, cells in MATRIX.items():
            if feature in ('modules', 'library_bundle', 'halt_code', 'diagnostics'):
                continue
            body = BODIES[feature]
            declarations = DECLARATIONS.get(feature, '')
            for target, entry in (('linux', 'int main(void)'),
                                  ('kernel', 'void kernel_main(void)')):
                if cells[target] == 'none':
                    continue
                with self.subTest(feature=feature, target=target):
                    generated = compile_html(wrap(body, target, declarations),
                                            target=target)
                    if target == 'linux' and 'arg="' in body:
                        # argv access needs the process arguments in main.
                        self.assertIn('int main(int argc, char **argv)', generated)
                    else:
                        self.assertIn(entry, generated)
                    self.assertTrue(check(wrap(body, target, declarations),
                                          target)['ok'])
            for target in ('ring3', 'browser'):
                if cells[target] == 'none':
                    continue
                with self.subTest(feature=feature, target=target):
                    source = wrap(body, 'user', declarations)
                    generated = compile_html(source, target='user')
                    self.assertIn('__attribute__((noreturn)) void htmlk_user_main(void)',
                                  generated)
                    self.assertTrue(check(source, 'user')['ok'])

    def test_structs_lower_with_one_slot_layout_on_all_three_c_targets(self):
        body = BODIES['structs']
        declarations = DECLARATIONS['structs']
        for target in ('linux', 'kernel', 'user'):
            with self.subTest(target=target):
                generated = compile_html(wrap(body, target, declarations), target=target)
                self.assertIn('struct htmlk_struct_Point { uint64_t htmlk_f_x; '
                              'uint64_t htmlk_f_y; };', generated)
                # The canonical slot form: signed fields sign-extended, never a
                # type-punned 32-bit store.
                self.assertIn('htmlk_f_x = (uint64_t)(int64_t)(', generated)

    def test_input_is_linux_only_and_refused_by_name_elsewhere(self):
        body = BODIES['input']
        linux = wrap(body, 'linux')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('int main(int argc, char **argv)',
                      compile_html(linux, target='linux'))
        for target in ('kernel', 'user'):
            with self.subTest(target=target):
                source = wrap(body, target)
                result = check(source, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
                self.assertIn('only supported on the Linux target',
                              result['diagnostics'][0]['message'])
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    if target == 'kernel':
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)
        # The kernel native object refuses it through the same front end.
        with self.assertRaisesRegex(CompileError,
                                    'only supported on the Linux target'):
            native_x86.compile_kernel_source(wrap(body, 'kernel'))

    def test_read_is_linux_only_and_refused_by_name_elsewhere(self):
        body = BODIES['read']
        linux = wrap(body, 'linux')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('htmlk_read_line(', compile_html(linux, target='linux'))
        for target in ('kernel', 'user'):
            with self.subTest(target=target):
                # <read> is placed first so the refusal names <read> itself
                # (a preceding bytes <let> would be refused on its own).
                refuse_body = ('<read into="buf" count="n" mode="line"/>'
                               '<let name="buf" type="bytes" length="8"/>'
                               '<let name="n" type="u64" value="0"/>'
                               '<print value="n"/>')
                source = wrap(refuse_body, target)
                result = check(source, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
                self.assertIn('only supported on the Linux target',
                              result['diagnostics'][0]['message'])
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    if target == 'kernel':
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)

    def test_bytes_is_linux_only_and_refused_by_name_elsewhere(self):
        body = BODIES['bytes']
        linux = wrap(body, 'linux')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('uint8_t htmlk_v_buf[8]', compile_html(linux, target='linux'))
        for target in ('kernel', 'user'):
            with self.subTest(target=target):
                source = wrap(body, target)
                result = check(source, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
                self.assertIn('only supported on the Linux target',
                              result['diagnostics'][0]['message'])
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    compile_html(source, target=target)
                with self.assertRaisesRegex(CompileError,
                                            'only supported on the Linux target'):
                    if target == 'kernel':
                        native_x86.compile_kernel_source(source)
                    else:
                        native_x86.compile_user_source(source)

    def test_halt_code_runs_on_linux_and_ring3_and_kernel_refuses(self):
        source = wrap('', 'kernel').replace('<halt/>', '<halt code="3"/>')
        result = check(source, 'kernel')
        self.assertFalse(result['ok'])
        self.assertEqual(result['diagnostics'][0]['code'], 'HK211_TARGET')
        linux = wrap('', 'linux').replace('<halt/>', '<halt code="3"/>')
        self.assertTrue(check(linux, 'linux')['ok'])
        self.assertIn('fflush(stdout) == EOF || ferror(stdout) ? 1 : 3',
                      compile_html(linux, target='linux'))
        source = ('<program><main><print>ok</print><halt code="3"/>'
                  '</main></program>')
        generated = compile_html(source, target='user')
        self.assertIn('htmlk_user_call(UINT64_C(1), UINT64_C(3));', generated)

    def test_front_ends_accept_halt_code_through_the_same_ir(self):
        source = ('<program><main><print>ok</print><halt code="3"/>'
                  '</main></program>')
        document = ir_export.export_source(source)
        self.assertEqual(document['entry'][-1]['kind'], 'halt')
        self.assertEqual(document['entry'][-1]['code'], 3)

    def test_a_struct_parameter_reaches_every_target(self):
        """M2-UX28: the last struct boundary is closed, not documented."""
        source = ('<program><struct name="Point"><field name="x" type="i64"/>'
                  '<field name="y" type="i64"/></struct>'
                  '<function name="sum2" params="p:Point" returns="i64">'
                  '<return value="p.x + p.y"/></function><main>'
                  '<let name="a" type="Point"/><set name="a.x" value="i64(3)"/>'
                  '<set name="a.y" value="i64(4)"/><print value="sum2(a)"/>'
                  '<print>ok</print><halt/></main></program>')
        self.assertTrue(check(source, 'linux')['ok'])
        # Generated C and the direct machine-code backends carry the parameter.
        native_x86.compile_source(source)
        native_x86.compile_user_source(source)
        # The browser IR schema carries the same whole value since M2-UX28.
        document = ir_export.export_source(source)
        self.assertEqual(document['functions'][0]['params'][0]['type']['kind'], 'struct')
        call = [node for node in document['entry']
                if node['kind'] == 'print_value'][0]['value']
        self.assertEqual(call['args'][0]['type'], 'struct:Point')

    def test_mod_imports_resolve_for_every_file_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'lib').mkdir()
            (root / 'lib/math.html').write_text(
                '<function name="sq" params="x:u64" returns="u64">'
                '<return value="x * x"/></function>', encoding='utf-8')
            program = ('<program><import path="./lib/math.html"/><main>'
                       '<print value="sq(6)"/><print>ok</print><halt/>'
                       '</main></program>')
            kernel_program = ('<kernel arch="x86_64"><import path="./lib/math.html"/>'
                              '<onboot><print value="sq(6)"/><print>ok</print>'
                              '<halt/></onboot></kernel>')
            for target, source in (('linux', program), ('user', program),
                                   ('kernel', kernel_program)):
                with self.subTest(target=target):
                    path = root / f'app-{target}.html'
                    path.write_text(source, encoding='utf-8')
                    result = check(source, target, file=str(path))
                    self.assertTrue(result['ok'], result['diagnostics'])
                    self.assertEqual(len(result['modules']), 1)

    def test_a_single_document_compile_refuses_modules_by_name(self):
        source = ('<program><import path="./lib/math.html"/><main>'
                  '<print>ok</print><halt/></main></program>')
        result = check(source, 'user', file='editor://htmlk-program.html')
        self.assertFalse(result['ok'])
        self.assertEqual(result['diagnostics'][0]['code'], 'HK230_IMPORT')


class PrivilegeBoundTests(unittest.TestCase):
    """Bounded cells refuse exactly what the document says they refuse."""

    def test_report_budget_is_a_ring3_bound_only(self):
        body = ''.join('<print value="1"/>' for _ in range(9))
        user = check(wrap(body, 'user'), 'user')
        self.assertFalse(user['ok'])
        self.assertEqual(user['diagnostics'][0]['code'], 'HK210_USER_TARGET')
        for target in ('linux', 'kernel'):
            with self.subTest(target=target):
                self.assertTrue(check(wrap(body, target), target)['ok'])

    def test_text_bounds_are_a_ring3_bound_only(self):
        body = '<print>가나다</print>'
        user = check(wrap(body, 'user'), 'user')
        self.assertFalse(user['ok'])
        self.assertIn('ASCII', user['diagnostics'][0]['message'])
        self.assertEqual(user['diagnostics'][0]['code'], 'HK214_USER_TEXT')
        self.assertIn('--target linux', user['diagnostics'][0]['hint'])
        for target in ('linux', 'kernel'):
            with self.subTest(target=target):
                self.assertTrue(check(wrap(body, target), target)['ok'])
        # 95 printable ASCII bytes (+ the final LF) is the bound itself; one
        # more byte is the same named Ring3-only refusal.
        self.assertTrue(check(wrap('<print>' + 'a' * 95 + '</print>', 'user'),
                               'user')['ok'])
        over = check(wrap('<print>' + 'a' * 96 + '</print>', 'user'), 'user')
        self.assertFalse(over['ok'])
        self.assertEqual(over['diagnostics'][0]['code'], 'HK214_USER_TEXT')
        self.assertIn('ASCII', over['diagnostics'][0]['message'])

    def test_ring3_needs_a_final_report_before_halt(self):
        # A declaration between the last report and <halt/> is legal everywhere
        # except Ring3, where the final top-level report must be unconditional
        # and immediately precede the halt.
        source = ('<program><main><print value="1"/>'
                  '<let name="x" value="2"/><halt/></main></program>')
        result = check(source, 'user')
        self.assertFalse(result['ok'])
        self.assertIn('final unconditional top-level <print>',
                      result['diagnostics'][0]['message'])
        self.assertTrue(check(source, 'linux')['ok'])


class BrowserBundleTests(unittest.TestCase):
    """The published Worker bundle is the canonical compiler, all of it."""

    def worker_files(self) -> list[str]:
        text = WORKER.read_text(encoding='utf-8')
        match = re.search(r'const FILES = \[(.*?)\];', text, re.S)
        self.assertIsNotNone(match, 'the Worker must declare its compiler files')
        return re.findall(r"'([^']+)'", match.group(1))

    def test_worker_publishes_exactly_the_canonical_modules(self):
        self.assertEqual(self.worker_files(), list(COMPILER_FILES),
                         'site/live/compiler-worker.mjs and '
                         'scripts/build_public_browser_compiler.py disagree')

    def test_modules_and_ir_are_published_because_diagnostics_imports_them(self):
        self.assertIn('modules.py', COMPILER_FILES)
        self.assertIn('modules.py', self.worker_files())
        source = (ROOT / 'compiler/diagnostics.py').read_text(encoding='utf-8')
        self.assertIn('from . import ir, modules', source)
        supplemental = (ROOT / 'scripts/build_public_browser_compiler.py').read_text(
            encoding='utf-8')
        self.assertIn("'compiler/ir.py': ('ir.py', 'compiler/ir.py')", supplemental)

    def test_published_manifest_matches_the_worker_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = build(Path(directory))
        self.assertEqual(set(manifest['files']), set(self.worker_files()))
        text = WORKER.read_text(encoding='utf-8')
        self.assertIn(f'const SCHEMA_VERSION = {manifest["schema_version"]};', text)
        self.assertIn(f"pyodide_version !== '{manifest['pyodide_version']}'", text)
        self.assertIn(f"meta.target !== '{manifest['target']}'", text)


class BrowserBackendTests(unittest.TestCase):
    """The browser IR schema and its code generator carry the same language."""

    def setUp(self):
        if node_binary() is None:
            self.skipTest('Node.js is required for the browser backend')

    def test_the_ir_schema_carries_struct_declarations_and_fields(self):
        document = ir_export.export_source(browser_source('structs'))
        entry = document['entry']
        declared = [node for node in entry if node['kind'] == 'struct_decl']
        self.assertEqual(len(declared), 1)
        self.assertEqual(declared[0]['binding']['type']['kind'], 'struct')
        self.assertEqual([field['name']
                          for field in declared[0]['binding']['type']['fields']],
                         ['x', 'y'])
        writes = [node for node in entry if node['kind'] == 'set_field']
        self.assertEqual([(node['index'], node['field']) for node in writes],
                         [(0, 'x'), (1, 'y')])
        reads = [node['value'] for node in entry
                 if node['kind'] == 'print_value' and node['value']['kind'] == 'binary']
        self.assertTrue(any(operand['kind'] == 'struct_field'
                            for node in reads for operand in (node['left'], node['right'])))

    def test_every_supported_feature_builds_a_valid_hkex(self):
        for feature, cells in MATRIX.items():
            if feature in ('modules', 'library_bundle', 'halt_code', 'diagnostics'):
                continue
            if cells['browser'] == 'none':
                continue
            with self.subTest(feature=feature):
                image = compile_browser_hkex(browser_source(feature))
                self.assertEqual(image[:4], b'HKEX')
                self.assertEqual(len(image),
                                 32 + int.from_bytes(image[12:16], 'little'))

    def test_struct_field_reads_keep_their_signed_width(self):
        image = compile_browser_hkex(
            (ROOT / 'examples/user-programs/html-struct-report.html').read_text(
                encoding='utf-8'))
        code = image[32:]
        # movsxd rax, eax sign-extends an i32 field read; the high 64-bit constant
        # proves the i64 write kept its canonical sign-extended slot form.
        self.assertIn(b'\x48\x63\xc0', code)
        self.assertIn(b'\x48\xb8\xf9\xff\xff\xff\xff\xff\xff\xff', code)

    def test_the_shipped_backend_refuses_unknown_struct_fields(self):
        document = ir_export.export_source(browser_source('structs'))
        document['entry'][1]['index'] = 2           # outside Point's two fields
        with tempfile.TemporaryDirectory() as directory:
            ir_path = Path(directory) / 'program.ir.json'
            out_path = Path(directory) / 'program.hke'
            ir_path.write_text(json.dumps(document), encoding='utf-8')
            done = subprocess.run(
                [node_binary(), str(ROOT / 'scripts/build_browser_hkex.mjs'),
                 '--ir', str(ir_path), '--out', str(out_path)],
                cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(done.returncode, 0,
                            'an out-of-range field index was accepted')


class RuntimeOracleTests(unittest.TestCase):
    """Real execution of the browser bytes where a CPU oracle exists."""

    def test_the_unicorn_oracle_executes_the_struct_program(self):
        if node_binary() is None:
            self.skipTest('Node.js is required for the browser backend')
        try:
            import unicorn  # noqa: F401
        except ImportError:
            self.skipTest('unicorn is not installed')
        done = subprocess.run([sys.executable,
                               str(ROOT / 'scripts/test_browser_hkex_cpu.py')],
                              cwd=ROOT, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, (done.stdout[-1200:], done.stderr[-1200:]))
        self.assertIn('BROWSER_HKEX_CPU_PASS html-struct-report', done.stdout)

    def test_struct_edge_semantics_match_the_native_backend(self):
        """Two independent backends, one language: the same bytes' worth of meaning.

        The Linux ELF runs directly on an x86-64 host (CI has one, and it needs
        no C toolchain). The browser HKEX runs on Unicorn in a child process —
        the kernel's own two-page layout — because a long unittest process can
        exhaust the QEMU translator buffer that Unicorn reserves.
        """
        if not (sys.platform.startswith('linux') and os.uname().machine == 'x86_64'):
            self.skipTest('needs an x86-64 Linux host for the native backend')
        try:
            import unicorn  # noqa: F401
        except ImportError:
            self.skipTest('unicorn is not installed')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            cases = {}
            for name, (source, expected) in EDGE_CASES.items():
                path = work / f'{name}.html'
                path.write_text(source, encoding='utf-8')
                cases[name] = {'source': str(path), 'expected': expected.decode()}
                binary = work / f'{name}.native'
                native_x86.compile_source(source).write(binary)
                binary.chmod(0o755)
                done = subprocess.run([str(binary)], capture_output=True, timeout=60)
                with self.subTest(case=name, backend='native-linux'):
                    self.assertEqual((done.returncode, done.stdout), (0, expected))
            script = work / 'oracle.py'
            script.write_text(ORACLE_SCRIPT, encoding='utf-8')
            payload = work / 'cases.json'
            payload.write_text(json.dumps(cases), encoding='utf-8')
            done = subprocess.run([sys.executable, str(script), str(payload)],
                                  cwd=ROOT, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, (done.stdout[-1500:], done.stderr[-1500:]))
        for name in EDGE_CASES:
            self.assertIn(f'PASS {name}', done.stdout)


#: Runs in a fresh interpreter: the shipped browser backend produces the image,
#: the shipped oracle executes those very bytes under the kernel's page layout.
ORACLE_SCRIPT = '''
import json, gc, pathlib, sys
sys.path.insert(0, '__ROOT__')
sys.path.insert(0, '__SCRIPTS__')
from scripts.build_browser_hkex import build
from test_browser_hkex_cpu import run
cases = json.loads(pathlib.Path(sys.argv[1]).read_text())
status = 0
for name, case in cases.items():
    image = pathlib.Path(sys.argv[1]).parent / (name + '.hke')
    build(pathlib.Path(case['source']), image)
    state = run(image.read_bytes())
    # Each Uc holds hook closures that reference it; release them before the
    # next emulator instance reserves its own translator buffer.
    gc.collect()
    rendered = ''.join(str(value) + chr(10) for value, _signed in state['reports'])
    rendered += ''.join(payload.decode('latin-1') for payload in state['texts'])
    expected = case['expected']
    if state['fault'] is not None or rendered != expected or state['exit'] != 0:
        print('FAIL', name, state['fault'], repr(rendered), repr(expected))
        status = 1
    else:
        print('PASS', name)
raise SystemExit(status)
'''.replace('__ROOT__', str(ROOT)).replace('__SCRIPTS__', str(ROOT / 'scripts'))


EDGE_CASES = {
    # Eight mixed-width fields: every slot keeps its canonical form and each
    # width wraps on its own boundary, like the generated C.
    'eight_fields': (
        '<program><struct name="Mix"><field name="a" type="u32"/>'
        '<field name="b" type="u64"/><field name="c" type="i32"/>'
        '<field name="d" type="i64"/><field name="e" type="u32"/>'
        '<field name="f" type="u64"/><field name="g" type="i32"/>'
        '<field name="h" type="i64"/></struct><main>'
        '<let name="m" type="Mix"/>'
        '<set name="m.a" value="u32(4294967295)"/>'
        '<set name="m.b" value="u64(18446744073709551615)"/>'
        '<set name="m.c" value="i32(-2147483648)"/>'
        '<set name="m.d" value="i64(-9223372036854775808)"/>'
        '<set name="m.e" value="m.a + u32(2)"/>'
        '<set name="m.f" value="m.b + u64(2)"/>'
        '<set name="m.g" value="m.c - i32(1)"/>'
        '<set name="m.h" value="m.d - i64(1)"/>'
        '<print value="m.e"/><print value="m.f"/><print value="m.g"/>'
        '<print value="m.h"/><print>mix ok</print><halt/></main></program>',
        b'1\n1\n2147483647\n9223372036854775807\nmix ok\n'),
    # A struct local inside a loop body and an if body, passed to a function,
    # next to an array in the same frame.
    'nested_scopes': (
        '<program><struct name="P"><field name="x" type="u64"/>'
        '<field name="y" type="u64"/></struct>'
        '<function name="sum2" params="a:u64,b:u64" returns="u64">'
        '<return value="a + b"/></function><main>'
        '<let name="n" type="u64" value="0"/><let name="acc" type="u64" value="0"/>'
        '<repeat times="3"><let name="p" type="P"/><set name="p.x" value="n"/>'
        '<set name="p.y" value="n + 1"/>'
        '<set name="acc" value="acc + sum2(p.x, p.y)"/>'
        '<set name="n" value="n + 1"/></repeat>'
        '<if test="acc == 9"><let name="q" type="P"/>'
        '<set name="q.x" value="acc"/><print value="q.x"/></if>'
        '<array name="xs" type="u64" length="2"/>'
        '<store name="xs" index="0" value="acc"/>'
        '<print value="xs[0]"/><print>scope ok</print><halt/></main></program>',
        b'9\n9\nscope ok\n'),
    # A signed 32-bit field: read sign-extends, conversion widens, comparison and
    # self-multiplication stay inside the declared width.
    'signed_field': (
        '<program><struct name="Acc"><field name="v" type="i32"/></struct><main>'
        '<let name="a" type="Acc"/><set name="a.v" value="i32(-3)"/>'
        '<print value="i64(a.v) * i64(2)"/>'
        '<if test="a.v &lt; i32(0)"><print value="1"/></if>'
        '<set name="a.v" value="a.v * a.v"/><print value="a.v"/>'
        '<print>sign ok</print><halt/></main></program>',
        b'-6\n1\n9\nsign ok\n'),
}


class LibraryBundleParityTests(unittest.TestCase):
    """`--library` composition reaches every target, the browser included."""

    BODY = '<print value="extra(41)"/>'
    LIBRARY = ('<function name="extra" params="x:u64" returns="u64">'
               '<return value="x + 1"/></function>')

    def bundle(self, directory: Path, target: str, body: str | None = None,
               library: str | None = None) -> str:
        app = directory / 'app.html'
        app.write_text(wrap(body if body is not None else self.BODY, target),
                       encoding='utf-8')
        lib = directory / 'lib.html'
        lib.write_text(library if library is not None else self.LIBRARY,
                       encoding='utf-8')
        out = directory / f'bundle-{target}.html'
        done = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/htmlk.py'), 'bundle', str(app),
             '--library', str(lib), '--target', target, '--out', str(out)],
            cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertEqual(done.returncode, 0, (done.stdout[-800:], done.stderr[-800:]))
        return out.read_text(encoding='utf-8')

    def test_every_file_target_compiles_the_bundled_document(self):
        for target in ('linux', 'kernel', 'user'):
            with self.subTest(target=target):
                with tempfile.TemporaryDirectory() as directory:
                    text = self.bundle(Path(directory), target)
                self.assertEqual(modules.scan(text).imports, ())
                emitted = compile_html(text, target=target)
                self.assertIn('htmlk_fn_extra', emitted)

    def test_the_bundled_program_really_runs_on_linux(self):
        if not (sys.platform.startswith('linux') and os.uname().machine == 'x86_64'):
            self.skipTest('needs an x86-64 Linux host for the direct backend')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            text = self.bundle(work, 'linux')
            binary = work / 'bundled'
            native_x86.compile_source(text).write(binary)
            done = subprocess.run([str(binary)], capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (0, b'42\nok\n'))

    def test_the_browser_cell_is_bounded_by_the_editor_input_size(self):
        """A bundle is one document, so the workbench's input bound is the limit."""
        limit = int(re.search(r'export const SOURCE_LIMIT = (\d+);',
                              EDITOR.read_text(encoding='utf-8')).group(1))
        self.assertIn(f'const MAX_EDITOR_BYTES = {limit};',
                      WORKER.read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            text = self.bundle(Path(directory), 'user')
        self.assertEqual(MATRIX['library_bundle']['browser'], 'bounded')
        # A bundle that fits the editor is one target-"user" document, so the
        # browser front end and its code generator carry it.
        self.assertLessEqual(len(text.encode('utf-8')), limit)
        self.assertTrue(ir_export.export_source(text)['entry'])
        if node_binary() is not None:
            self.assertEqual(compile_browser_hkex(text)[:4], b'HKEX')
        # Above the bound the workbench refuses the source before compiling;
        # that refusal lives in its own test (scripts/test_live_editor.mjs).
        self.assertGreater(len(text.encode('utf-8') * 40), limit)

    def test_a_library_may_hold_no_import_and_the_documentation_says_so(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / 'app.html'
            app.write_text(wrap(self.BODY, 'linux'), encoding='utf-8')
            lib = Path(directory) / 'lib.html'
            lib.write_text('<import path="./other.html"/>\n' + self.LIBRARY,
                           encoding='utf-8')
            done = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/htmlk.py'), 'bundle',
                 str(app), '--library', str(lib), '--target', 'linux',
                 '--out', str(Path(directory) / 'out.html')],
                cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('HK230_IMPORT', done.stdout + done.stderr)
        self.assertIn('must not declare <import>', done.stdout + done.stderr)


class NativeBackendParityTests(unittest.TestCase):
    """The direct machine-code backends accept the same language subset."""

    def test_every_supported_feature_compiles_without_a_c_toolchain(self):
        for feature, cells in MATRIX.items():
            if feature in ('modules', 'library_bundle', 'halt_code', 'diagnostics'):
                continue
            body = BODIES[feature]
            declarations = DECLARATIONS.get(feature, '')
            for backend, matrix_key, wrap_target in (
                    ('linux', 'linux', 'linux'),
                    ('ring3', 'ring3', 'user'),
                    ('kernel', 'kernel', 'kernel')):
                if cells[matrix_key] == 'none':
                    continue
                with self.subTest(feature=feature, backend=backend):
                    source = wrap(body, wrap_target, declarations)
                    if backend == 'linux':
                        native_x86.compile_source(source)
                    elif backend == 'ring3':
                        native_x86.compile_user_source(source)
                    else:
                        native_x86.compile_kernel_source(source)


class SharedDiagnosticsTests(unittest.TestCase):
    """One catalog: the same broken source reports the same code everywhere."""

    def test_unknown_tag_reports_hk101_on_every_target(self):
        source = '<program><main><bogus/><print>ok</print><halt/></main></program>'
        kernel_source = ('<kernel arch="x86_64"><onboot><bogus/><print>ok</print>'
                         '<halt/></onboot></kernel>')
        for target, source_text in (('linux', source), ('user', source),
                                    ('kernel', kernel_source)):
            with self.subTest(target=target):
                result = check(source_text, target)
                self.assertFalse(result['ok'])
                self.assertEqual(result['diagnostics'][0]['code'], 'HK101_TAG')


if __name__ == '__main__':
    unittest.main()
