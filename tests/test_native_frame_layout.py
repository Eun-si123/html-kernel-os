"""N2.15: size-ordered frame layout, in displacements and in exact bytes.

The slice changes no lowering: it changes *where in the frame* a binding lives,
so that the small blocks (scalars, loop counters, small arrays) sit within the
one-byte displacement that ``-128..127`` covers and only the big array blocks
keep a four-byte displacement. Every class below therefore has:

* a positive (the displacement of the named binding is inside the short range),
* a neighbouring negative on the same source with the pass switched off (it
  keeps source order, which is what Ring3 and the kernel object still get),
* a byte-level assertion that the emitter really emits the short form, not only
  that the frame says so,
* and an execution case that compares the two layouts on the same source,
  including a bounds fault, so the change is shown to be layout-only.

N2.16 replaced the size-only order with a weighted one (`pass` unchanged, see
`tests/test_native_frame_weights.py`). Every case here still holds: the
fixtures below either have equal access weights, where the weighted rule is the
size rule, or a hotter block that is also a smaller one. The one test that
pinned "equal-sized blocks keep source order" now pins equal-*weight* blocks,
because a one-word block that is read more often than its neighbour now takes
the nearer displacement by design.
"""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from compiler.ir import lower
from compiler.native_x86 import _CodeGen, _make_frame, compile_source

HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"


def function_source(body, params="x:u64"):
    return ('<program><function name="mix" ' + f'params="{params}" returns="u64">'
            f'{body}</function>'
            '<main><print value="mix(5)"/><halt/></main></program>')


# A 31-word array (248 bytes) declared before an 8-word one: in source order
# both push every later block past the short displacement.
TWO_ARRAYS = function_source(
    '<array name="big" type="u64" length="31"/>'
    '<array name="small" type="u64" length="8"/>'
    '<let name="i" type="u64" value="x % 8"/>'
    '<store name="small" index="i" value="x"/>'
    '<return value="small[i] + big[0]"/>')

# A big array declared before a scalar that has to keep a slot (the once-read
# top-level ``tail`` is not a register candidate; N2.62 gives the loop-body
# nested ``t`` one of the leftover registers instead).
BIG_ARRAY_AND_SCALAR = function_source(
    '<array name="big" type="u64" length="31"/>'
    '<let name="k" type="u64" value="0"/>'
    '<repeat times="4">'
    '<let name="t" type="u64" value="k + 1"/>'
    '<set name="k" value="t + big[0]"/>'
    '</repeat>'
    '<let name="tail" type="u64" value="k + x"/>'
    '<return value="tail"/>')

SCALARS_ONLY = function_source(
    '<let name="a" type="u64" value="x + 1"/>'
    '<let name="b" type="u64" value="a + 2"/>'
    '<repeat times="3"><set name="b" value="b + a"/></repeat>'
    '<return value="a + b"/>')


def body_and_params(source, name="mix"):
    program = lower(source, target="linux")
    function = next(fn for fn in program.functions if fn.name == name)
    return function.body, function.params


def frame_of(source, *, compact, register_locals=False):
    body, params = body_and_params(source)
    return _make_frame(body, params, register_locals=register_locals,
                       compact_layout=compact)


def emitted(source):
    generator = _CodeGen(lower(source, target="linux"))
    generator.run()
    return bytes(generator.asm.code)


def emitted_source_order(source):
    """Emit the same source with the frame layout pass switched off."""
    import compiler.native_x86 as native

    real = native._make_frame

    def source_order(*arguments, **keywords):
        keywords["compact_layout"] = False
        return real(*arguments, **keywords)

    with mock.patch.object(native, "_make_frame", source_order):
        return emitted(source)


def binding_of(source, name, function="mix"):
    program = lower(source, target="linux")
    body = next(fn for fn in program.functions if fn.name == function).body

    def walk(nodes):
        for node in nodes:
            binding = getattr(node, "binding", None)
            if binding is not None and getattr(binding, "name", None) == name:
                return binding.id
            nested = list(getattr(node, "body", ()) or ()) + list(
                getattr(node, "alternative", ()) or ())
            found = walk(nested) if nested else None
            if found is not None:
                return found
        return None

    return walk(body)


class FrameLayoutTests(unittest.TestCase):
    """Where each block lands, with and without the pass."""

    def test_small_blocks_sit_nearest_the_frame_pointer(self):
        compact = frame_of(TWO_ARRAYS, compact=True)
        small = compact.slots[binding_of(TWO_ARRAYS, "small")]
        big = compact.slots[binding_of(TWO_ARRAYS, "big")]
        # Smallest block first, biggest last: the 8-word array is inside the
        # short window and the 31-word block is below it.
        self.assertGreaterEqual(small, -128)
        self.assertLess(small, 0)
        self.assertEqual(big, small - 8 * 31)

    def test_source_order_keeps_the_far_displacements(self):
        ordered = frame_of(TWO_ARRAYS, compact=False)
        small = ordered.slots[binding_of(TWO_ARRAYS, "small")]
        big = ordered.slots[binding_of(TWO_ARRAYS, "big")]
        # Declared order: the 31-word block, then the 8-word one below it, so
        # neither is inside the short window (the parameter is above both).
        self.assertEqual(small, big - 8 * 8)
        self.assertLess(small, -128)

    def test_a_scalar_after_a_big_array_takes_the_short_displacement(self):
        compact = frame_of(BIG_ARRAY_AND_SCALAR, compact=True)
        ordered = frame_of(BIG_ARRAY_AND_SCALAR, compact=False)
        local = binding_of(BIG_ARRAY_AND_SCALAR, "tail")
        self.assertGreaterEqual(compact.slots[local], -128)
        self.assertLess(ordered.slots[local], -128)

    def test_equal_weight_blocks_keep_source_order(self):
        # Two parameters, each read once and never stored: equal size and equal
        # access weight, so the weighted order (N2.16) has nothing to prefer and
        # keeps source order -- which is where the size-only order also put them.
        source = ('<program><function name="mix" params="x:u64, y:u64" returns="u64">'
                  '<return value="x + y"/></function>'
                  '<main><print value="mix(5, 6)"/><halt/></main></program>')
        compact = frame_of(source, compact=True)
        ordered = frame_of(source, compact=False)
        self.assertEqual(compact.slots, ordered.slots)

    def test_the_frame_size_is_unchanged(self):
        for source in (TWO_ARRAYS, BIG_ARRAY_AND_SCALAR, SCALARS_ONLY):
            compact = frame_of(source, compact=True)
            ordered = frame_of(source, compact=False)
            self.assertEqual(compact.size, ordered.size)
            self.assertEqual(sorted(compact.slots.keys()), sorted(ordered.slots.keys()))
            self.assertEqual(len(compact.temps), len(ordered.temps))

    def test_every_block_is_still_eight_byte_aligned(self):
        for source in (TWO_ARRAYS, BIG_ARRAY_AND_SCALAR, SCALARS_ONLY):
            frame = frame_of(source, compact=True)
            for slot in list(frame.slots.values()) + list(frame.temps.values()):
                self.assertEqual(slot % 8, 0)
                self.assertLess(slot, 0)

    def test_loop_counters_are_allocated_from_the_same_sorted_pool(self):
        body = ('<array name="big" type="u64" length="31"/>'
                '<let name="v" type="u64" value="x"/>'
                '<repeat times="4"><set name="v" value="v + big[0]"/></repeat>'
                '<return value="v"/>')
        source = function_source(body)
        frame = frame_of(source, compact=True)
        for slot in frame.temps.values():
            self.assertGreaterEqual(slot, -128)
            self.assertNotIn(slot, frame.slots.values())


@unittest.skipUnless(HOST, "native emission requires x86-64 Linux")
class EmissionTests(unittest.TestCase):
    """The emitted bytes, not only the frame record."""

    def test_a_scalar_slot_store_uses_the_one_byte_displacement(self):
        frame = frame_of(BIG_ARRAY_AND_SCALAR, compact=True, register_locals=True)
        slot = frame.slots[binding_of(BIG_ARRAY_AND_SCALAR, "tail")]
        self.assertGreaterEqual(slot, -128)
        text = emitted(BIG_ARRAY_AND_SCALAR)
        self.assertIn(b"\x48\x89\x45" + bytes([slot & 0xFF]), text)
        long_form = b"\x48\x89\x85" + slot.to_bytes(4, "little", signed=True)
        self.assertNotIn(long_form, text)

    def test_switching_the_pass_off_emits_the_long_form(self):
        frame = frame_of(BIG_ARRAY_AND_SCALAR, compact=False, register_locals=True)
        slot = frame.slots[binding_of(BIG_ARRAY_AND_SCALAR, "tail")]
        self.assertLess(slot, -128)
        text = emitted_source_order(BIG_ARRAY_AND_SCALAR)
        long_form = b"\x48\x89\x85" + slot.to_bytes(4, "little", signed=True)
        self.assertIn(long_form, text)

    def test_an_indexed_array_base_uses_the_one_byte_displacement(self):
        frame = frame_of(TWO_ARRAYS, compact=True, register_locals=True)
        slot = frame.slots[binding_of(TWO_ARRAYS, "small")]
        self.assertGreaterEqual(slot, -128)
        # MOV [RBP + R9*8 + disp8], RAX (mod=01, rm=SIB, base=RBP); R9 is the
        # index register this fixture's loop assigns deterministically.
        short = b"\x4a\x89\x44\xcd" + bytes([slot & 0xFF])
        self.assertIn(short, emitted(TWO_ARRAYS))
        ordered = frame_of(TWO_ARRAYS, compact=False, register_locals=True)
        far = ordered.slots[binding_of(TWO_ARRAYS, "small")]
        long_form = b"\x4a\x89\x84\xcd" + far.to_bytes(4, "little", signed=True)
        ordered_text = emitted_source_order(TWO_ARRAYS)
        self.assertIn(long_form, ordered_text)
        self.assertNotIn(short, ordered_text)

    def test_a_frame_of_one_word_blocks_is_byte_identical(self):
        self.assertEqual(emitted(SCALARS_ONLY), emitted_source_order(SCALARS_ONLY))

    def test_the_layout_is_deterministic(self):
        self.assertEqual(emitted(TWO_ARRAYS), emitted(TWO_ARRAYS))


@unittest.skipUnless(HOST, "native execution requires x86-64 Linux")
class ExecutionTests(unittest.TestCase):
    """Same source, both layouts: same stdout, same exit status, same faults."""

    CASES = {
        "array and scalar in one frame": function_source(
            '<array name="big" type="u64" length="31"/>'
            '<array name="small" type="u64" length="8"/>'
            '<let name="k" type="u64" value="x"/>'
            '<repeat times="6">'
            '<let name="slot" type="u64" value="k % 8"/>'
            '<store name="small" index="slot" value="k * 3 + 1"/>'
            '<set name="k" value="k + small[slot] + big[17]"/>'
            '</repeat>'
            '<return value="k"/>'),
        "division after a big array": function_source(
            '<array name="big" type="u64" length="20"/>'
            '<let name="d" type="u64" value="x % 7 + 1"/>'
            '<repeat times="5"><let name="q" type="u64" value="d * 2"/>'
            '<set name="d" value="q + big[3]"/></repeat>'
            '<return value="d / 3"/>'),
        "bounds fault with a small array behind a big one": function_source(
            '<array name="big" type="u64" length="40"/>'
            '<array name="small" type="u64" length="4"/>'
            '<let name="i" type="u64" value="x"/>'
            '<return value="small[i] + big[0]"/>'),
    }

    def run_image(self, image, work):
        target = work / "case"
        image.write(target)
        return subprocess.run([str(target)], capture_output=True, timeout=20, check=False)

    def compare(self, source):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "a").mkdir()
            (work / "b").mkdir()
            compact = self.run_image(compile_source(source), work / "a")
            ordered = self.run_image(compile_source_without_layout(source), work / "b")
        self.assertEqual((compact.returncode, compact.stdout, compact.stderr),
                         (ordered.returncode, ordered.stdout, ordered.stderr))
        return compact

    def test_the_two_layouts_agree(self):
        for name, source in self.CASES.items():
            with self.subTest(name):
                result = self.compare(source)
                self.assertIn(result.returncode, (0, 66))

    def test_the_bounds_fault_is_unchanged(self):
        source = self.CASES["bounds fault with a small array behind a big one"]
        result = self.compare(source)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (66, b"", b"HTMLK_ARRAY_BOUNDS\n"))


def compile_source_without_layout(source):
    import compiler.native_x86 as native

    real = native._make_frame

    def source_order(*arguments, **keywords):
        keywords["compact_layout"] = False
        return real(*arguments, **keywords)

    with mock.patch.object(native, "_make_frame", source_order):
        return native.compile_source(source)


if __name__ == "__main__":
    unittest.main()
