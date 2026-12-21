"""N2.16: frame blocks ordered by weighted access density, not by size alone.

N2.15 placed the smallest block nearest ``rbp`` and pushed anything large out of
the 128 bytes a one-byte displacement reaches, which is why a hot two-word array
in ``monte-carlo-pi`` ended up below sixteen cold scalars and cost that program
three bytes. This slice keeps the same blocks, sizes and frame size and changes
only which block takes the short displacement: the bytes the short form saves
per byte of window, counted from the memory operands the emitter issues, decide
the order. The classes below therefore pin

* the count itself (a store counts, a read counts, a loop does not multiply --
  this is static code size, not run time),
* the order rule and its two guards (equal weights are the old size order, and a
  block larger than the window never takes it),
* the emitted bytes of the same source under both layouts,
* and the corpus, where no program may grow and ``monte-carlo-pi`` must shrink.
"""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from compiler.native_x86 import (
    RAX, _Assembler, _SHORT_DISPLACEMENT_BYTES, _frame_access_weights, _make_frame,
    _weighted_block_order, compile_kernel_source, compile_source,
    compile_user_source,
)
from tests.test_native_frame_layout import binding_of, body_and_params, emitted

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def program(body, params="x:u64", call="mix(5)"):
    return ('<program><function name="mix" ' + f'params="{params}" returns="u64">'
            f'{body}</function><main><print value="{call}"/></main></program>')


def weights_of(source, name="mix"):
    body, _params = body_and_params(source, name)
    return _frame_access_weights(body)


def frame_of(source, *, compact, register_locals=True, name="mix"):
    body, params = body_and_params(source, name)
    return _make_frame(body, params, register_locals=register_locals,
                       compact_layout=compact)


def emitted_source_order(source):
    """The same source emitted with the layout pass switched off."""
    import compiler.native_x86 as native

    real = native._make_frame

    def source_order(*arguments, **keywords):
        keywords["compact_layout"] = False
        return real(*arguments, **keywords)

    with mock.patch.object(native, "_make_frame", source_order):
        return emitted(source)


def image_without_layout(source):
    import compiler.native_x86 as native

    real = native._make_frame

    def source_order(*arguments, **keywords):
        keywords["compact_layout"] = False
        return real(*arguments, **keywords)

    with mock.patch.object(native, "_make_frame", source_order):
        return native.compile_source(source)


# A cold pile of one-word bindings (each stored and read exactly once, so no
# register home takes it) around one hot four-word array. Size alone would put
# all thirteen scalars first and the array below the window; access weight puts
# the array -- reached ten times -- nearest rbp instead.
def hot_array_source(reads=9, cold=14):
    lets = "".join(f'<let name="v{i}" type="u64" value="x + {i}"/>'
                   for i in range(1, cold + 1))
    hot = "".join('<set name="acc" value="acc + bins[i]"/>' for _ in range(reads))
    half = (cold + 1) // 2
    first = " + ".join(f"v{i}" for i in range(1, half + 1))
    second = " + ".join(f"v{i}" for i in range(half + 1, cold + 1))
    return program(lets
                   + '<array name="bins" type="u64" length="4"/>'
                   + '<let name="i" type="u64" value="x % 4"/>'
                   + '<let name="acc" type="u64" value="0"/>'
                   + '<store name="bins" index="i" value="v1"/>'
                   + hot
                   + f'<let name="lo" type="u64" value="{first}"/>'
                   + f'<let name="hi" type="u64" value="{second}"/>'
                   + '<return value="lo + hi + acc"/>')


HOT_ARRAY = hot_array_source()


class WeightTests(unittest.TestCase):
    """What one block is charged: the memory operands, statically."""

    def test_a_declaration_counts_its_store_and_every_read(self):
        source = program('<let name="a" type="u64" value="1"/>'
                         '<repeat times="4"><set name="a" value="a + 1"/></repeat>'
                         '<return value="a"/>')
        # store, store, the read in the set and the read in the return: four
        # operands. A loop multiplier would make it ten and would describe run
        # time, not bytes.
        self.assertEqual(weights_of(source)[binding_of(source, "a")], 4)

    def test_an_array_reference_counts_its_base_once(self):
        source = program('<array name="t" type="u64" length="4"/>'
                         '<for name="i" from="0" to="3">'
                         '<store name="t" index="i" value="x"/></for>'
                         '<let name="k" type="u64" value="x % 4"/>'
                         '<return value="t[k]"/>')
        counts = weights_of(source)
        # One store and one load: the array's base is named once per access
        # however the index is computed.
        self.assertEqual(counts[binding_of(source, "t")], 2)
        self.assertEqual(counts[binding_of(source, "k")], 2)

    def test_a_loop_counter_is_compared_and_updated(self):
        source = program('<let name="n" type="u64" value="0"/>'
                         '<while test="n &lt; x" max="8"><set name="n" value="n + 1"/></while>'
                         '<return value="n"/>')
        body, params = body_and_params(source)
        counts = _frame_access_weights(body)
        self.assertEqual(counts[binding_of(source, "n")], 5)
        # The hidden counter of the while gets a slot of its own and is charged
        # the compare and the update, not one statement. Both records come from
        # one lowering, because a counter is keyed by its node.
        frame = _make_frame(body, params, register_locals=False, compact_layout=False)
        self.assertEqual([counts[key] for key in frame.temps], [2])

    def test_a_struct_field_read_counts_its_block(self):
        source = ('<program><struct name="P">'
                  '<field name="a" type="u64"/><field name="b" type="u64"/></struct>'
                  '<function name="mix" params="x:u64" returns="u64">'
                  '<let name="p" type="P"/><set name="p.a" value="x"/>'
                  '<return value="p.a + p.b"/></function>'
                  '<main><print value="mix(5)"/></main></program>')
        # One field write and two field reads of the same two-word block.
        self.assertEqual(weights_of(source)[binding_of(source, "p")], 3)


class OrderTests(unittest.TestCase):
    """Which block takes the window, and the two guards on that choice."""

    def test_equal_weights_keep_the_size_order(self):
        blocks = [(8, "slot", 0), (16, "slot", 1), (8, "slot", 2), (16, "slot", 3)]
        same = {key: 1 for _size, _kind, key in blocks}
        self.assertEqual(_weighted_block_order(blocks, same), sorted(blocks, key=lambda b: b[0]))

    def test_a_block_larger_than_the_window_goes_last_however_hot(self):
        blocks = [(160, "slot", 1), (8, "slot", 2)]
        order = _weighted_block_order(blocks, {1: 100, 2: 1})
        self.assertEqual(order, [(8, "slot", 2), (160, "slot", 1)])

    def test_the_window_is_filled_to_its_capacity_and_no_further(self):
        blocks = [(16, "slot", index) for index in range(9)]
        order = _weighted_block_order(blocks, {})
        self.assertEqual(order[:8], blocks[:8])
        self.assertEqual(order[8], blocks[8])
        self.assertEqual(sum(size for size, _kind, _key in order[:8]), _SHORT_DISPLACEMENT_BYTES)

    def test_the_hot_array_takes_the_window(self):
        compact = frame_of(HOT_ARRAY, compact=True)
        ordered = frame_of(HOT_ARRAY, compact=False)
        bins = binding_of(HOT_ARRAY, "bins")
        self.assertGreaterEqual(compact.slots[bins], -_SHORT_DISPLACEMENT_BYTES)
        self.assertLess(ordered.slots[bins], -_SHORT_DISPLACEMENT_BYTES)
        # The frame itself is untouched: same size, same blocks, same values.
        self.assertEqual(compact.size, ordered.size)
        self.assertEqual(sorted(compact.slots), sorted(ordered.slots))

    def test_only_blocks_that_fit_sit_inside_the_window(self):
        frame = frame_of(HOT_ARRAY, compact=True)
        inside = [slot for slot in frame.slots.values()
                  if slot >= -_SHORT_DISPLACEMENT_BYTES]
        self.assertLessEqual(len(inside) * 8, _SHORT_DISPLACEMENT_BYTES)
        self.assertTrue(any(slot < -_SHORT_DISPLACEMENT_BYTES
                            for slot in frame.slots.values()))

    def test_the_order_is_deterministic(self):
        self.assertEqual(frame_of(HOT_ARRAY, compact=True).slots,
                         frame_of(HOT_ARRAY, compact=True).slots)


@unittest.skipUnless(HOST, "native emission requires x86-64 Linux")
class EmissionTests(unittest.TestCase):
    """The same source in both layouts: the bytes, not only the frame record."""

    def test_the_hot_array_moves_from_disp32_to_disp8(self):
        body, params = body_and_params(HOT_ARRAY)
        frame = _make_frame(body, params, register_locals=True, call_free=True,
                            compact_layout=True)
        index = frame.registers[binding_of(HOT_ARRAY, "i")]

        def store(displacement):
            asm = _Assembler(compact_frame=True)
            asm.mov_store_indexed(index, displacement, RAX)
            return bytes(asm.code)

        short = store(-32)                                     # disp8
        long_form = store(-136)                                # disp32
        compact = emitted(HOT_ARRAY)
        ordered = emitted_source_order(HOT_ARRAY)
        self.assertIn(short, compact)
        self.assertNotIn(long_form, compact)
        self.assertIn(long_form, ordered)
        self.assertNotIn(short, ordered)

    def test_the_program_is_shorter_and_still_deterministic(self):
        compact = emitted(HOT_ARRAY)
        self.assertLess(len(compact), len(emitted_source_order(HOT_ARRAY)))
        self.assertEqual(compact, emitted(HOT_ARRAY))

    def test_ring3_and_kernel_never_weigh_blocks(self):
        user_source = (EXAMPLES / "user-programs" / "html-hello.html").read_text(encoding="utf-8")
        kernel_source = (EXAMPLES / "kernel.html").read_text(encoding="utf-8")
        exploding = mock.Mock(side_effect=AssertionError("weighing used off the Linux path"))
        with mock.patch("compiler.native_x86._frame_access_weights", exploding), \
                mock.patch("compiler.native_x86._weighted_block_order", exploding):
            user = compile_user_source(user_source)
            kernel = compile_kernel_source(kernel_source)
        self.assertEqual(exploding.call_count, 0)
        self.assertEqual(user.image, compile_user_source(user_source).image)
        self.assertEqual(kernel.obj, compile_kernel_source(kernel_source).obj)


@unittest.skipUnless(HOST, "native execution requires x86-64 Linux")
class ExecutionTests(unittest.TestCase):
    """Both layouts run the same program: same stdout, status and fault."""

    CASES = {
        "hot array and cold scalars": HOT_ARRAY,
        "division behind a big array": program(
            '<array name="big" type="u64" length="20"/>'
            '<let name="d" type="u64" value="x % 7 + 1"/>'
            '<repeat times="5"><let name="q" type="u64" value="d * 2"/>'
            '<set name="d" value="q + big[3]"/></repeat>'
            '<return value="d / 3"/>'),
        "bounds fault behind a hot array": program(
            '<array name="big" type="u64" length="40"/>'
            '<array name="hot" type="u64" length="2"/>'
            '<let name="i" type="u64" value="x"/>'
            '<store name="hot" index="i % 2" value="x"/>'
            '<set name="i" value="i + hot[0] + big[0]"/>'
            '<return value="hot[i]"/>'),
    }

    def run_image(self, image, target):
        image.write(target / "program")
        return subprocess.run([str(target / "program")], capture_output=True, timeout=20, check=False)

    def compare(self, source):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "a").mkdir()
            (work / "b").mkdir()
            compact = self.run_image(compile_source(source), work / "a")
            ordered = self.run_image(image_without_layout(source), work / "b")
        self.assertEqual((compact.returncode, compact.stdout, compact.stderr),
                         (ordered.returncode, ordered.stdout, ordered.stderr))
        return compact

    def test_the_two_layouts_agree(self):
        for name, source in self.CASES.items():
            with self.subTest(name):
                self.assertIn(self.compare(source).returncode, (0, 66))

    def test_the_bounds_fault_is_unchanged(self):
        result = self.compare(self.CASES["bounds fault behind a hot array"])
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))


class CorpusTests(unittest.TestCase):
    """The fixed fourteen programs may shrink, never grow."""

    PROGRAMS = ("fibonacci", "rule30", "xoshiro256", "monte-carlo-pi", "crc32",
                "sort-search", "bitset-sieve", "rle-roundtrip", "tiny-cpu",
                "graph-bfs", "min-heap", "hash-table", "ring-buffer", "memory-pool")

    def test_no_program_grows(self):
        for name in self.PROGRAMS:
            source = (EXAMPLES / "algorithms" / f"{name}.html").read_text(encoding="utf-8")
            compact = len(compile_source(source).text)
            ordered = len(image_without_layout(source).text)
            with self.subTest(program=name):
                self.assertLessEqual(compact, ordered)

    def test_monte_carlo_pi_shrinks(self):
        source = (EXAMPLES / "algorithms" / "monte-carlo-pi.html").read_text(encoding="utf-8")
        self.assertLess(len(compile_source(source).text),
                        len(image_without_layout(source).text))


if __name__ == "__main__":
    unittest.main()
