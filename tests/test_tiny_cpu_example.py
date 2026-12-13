"""Independent reference interpreter for the bounded HTMLK virtual CPU."""
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.native_x86 import compile_source

SOURCE = Path(__file__).resolve().parents[1] / "examples/algorithms/tiny-cpu.html"
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
MASK = 2**64 - 1
DEFAULT = [4101, 4352, 4609, 8448, 12320, 24579, 20736, 17152, 0]


def reference(code):
    registers = [0] * 4
    memory = [0] * 16
    pc = steps = 0
    status = 4
    for _ in range(64):
        if pc >= len(code):
            status = 1
            break
        word = code[pc]
        pc += 1
        steps += 1
        if word == 0:
            status = 0
            break
        opcode, low = divmod(word, 4096)
        a, immediate = divmod(low, 256)
        b, reserved = divmod(immediate, 16)
        if opcode not in range(1, 8):
            status = 2
            break
        if (a >= 4 or
                (opcode in (2, 3, 7) and (b >= 4 or reserved)) or
                (opcode in (4, 5) and immediate >= 16) or
                (opcode == 6 and immediate >= len(code))):
            status = 3
            break
        if opcode == 1:
            registers[a] = immediate
        elif opcode == 2:
            registers[a] = (registers[a] + registers[b]) % (MASK + 1)
        elif opcode == 3:
            registers[a] = (registers[a] - registers[b]) % (MASK + 1)
        elif opcode == 4:
            registers[a] = memory[immediate]
        elif opcode == 5:
            memory[immediate] = registers[a]
        elif opcode == 6:
            pc = immediate if registers[a] else pc
        elif opcode == 7:
            registers[a] ^= registers[b]
    return [status, steps, pc, *registers, *memory]


def instruction(op, a, immediate):
    return op * 4096 + a * 256 + immediate


def source(code):
    text = SOURCE.read_text(encoding="utf-8")
    old = '<array name="code" values="' + ", ".join(map(str, DEFAULT)) + '"/>'
    assert text.count(old) == 1 and text.count('<let name="length" value="9"/>') == 1
    assert len(code) <= 32
    text = text.replace(old, '<array name="code" values="' +
                        ", ".join(map(str, code or [0])) + '"/>')
    return text.replace('<let name="length" value="9"/>',
                        f'<let name="length" value="{len(code)}"/>')


def programs():
    yield "default sum loop", DEFAULT
    yield "empty", []
    yield "halt", [0]
    yield "missing halt", [0x1001]
    yield "untaken jump", [0x6002, 0x1107, 0]
    yield "taken jump", [0x1001, 0x6003, 0x1107, 0]
    yield "self-loop exhausts fuel", [0x1001, 0x6001]
    yield "last instruction halts at step 64", [0x101E, 0x1101, 0x3010, 0x6002, 0x7000, 0]
    # 31 decrements and branches + two initial instructions = 64;
    # the subsequent HALT is not reached until step 65.
    yield "fuel before halt", [0x101F, 0x1101, 0x3010, 0x6002, 0]
    yield "wraparound and XOR", [0x1101, 0x3010, 0x500F, 0x420F, 0x2010, 0x7200, 0]
    yield "register self operation", [0x10FF, 0x2000, 0x7000, 0]
    yield "zeroed last memory slot", [0x430F, 0]
    yield "invalid opcode", [0x8000]
    yield "invalid halt encoding", [1]
    yield "wide instruction", [65536]
    yield "maximum word", [MASK]
    yield "invalid register", [0x1401]
    yield "invalid source register", [0x2040]
    yield "invalid reserved nibble", [0x2011]
    yield "invalid load address", [0x4010]
    yield "invalid store address", [0x50FF]
    yield "invalid jump even when not taken", [0x6001]
    yield "preserve state at fault", [0x10FF, 0x500F, 0x500F, 0x8000]
    yield "maximum program length", [0x1001] * 31 + [0]
    rng = random.Random(20261214)
    for i in range(24):
        code = []
        for _ in range(rng.randrange(1, 32)):
            op = rng.choice((1, 2, 3, 4, 5, 7))
            a = rng.randrange(4)
            imm = (rng.randrange(256) if op == 1 else
                   rng.randrange(16) if op in (4, 5) else rng.randrange(4) * 16)
            code.append(instruction(op, a, imm))
        yield f"seeded straight-line {i}", code + [0]


class SourceTests(unittest.TestCase):
    def test_reference_known_answers(self):
        self.assertEqual(reference(DEFAULT), [0, 21, 9, 0, 15, 1, 15, 15] + [0] * 15)
        self.assertEqual(reference([])[:3], [1, 0, 0])
        self.assertEqual(reference([0x1001, 0x6001])[:3], [4, 64, 1])
        self.assertEqual(reference([0x1101, 0x3010, 0])[:7], [0, 3, 3, MASK, 1, 0, 0])
        self.assertEqual(reference([0x6001])[:3], [3, 1, 1])
        self.assertEqual(reference([0x8000])[:3], [2, 1, 1])
        self.assertEqual(reference([0x101E, 0x1101, 0x3010, 0x6002, 0x7000, 0])[:3], [0, 64, 6])
        self.assertEqual(reference([0x101F, 0x1101, 0x3010, 0x6002, 0])[:3], [4, 64, 4])

    def test_source_compiles(self):
        text = SOURCE.read_text(encoding="utf-8")
        compile_html(text, target="linux")
        self.assertEqual(compile_source(text).elf[:4], b"\x7fELF")


@unittest.skipUnless(HOST, "generated ELF requires Linux x86-64")
class ExecutionTests(unittest.TestCase):
    def check_programs(self, backend):
        for label, code in programs():
            with self.subTest(backend=backend, label=label):
                text = source(code)
                expected = "".join(f"{n}\n" for n in reference(code)).encode("ascii")
                with tempfile.TemporaryDirectory(prefix="htmlk-tiny-cpu-") as directory:
                    path = Path(directory) / "program"
                    if backend == "native":
                        compile_source(text).write(path)
                    else:
                        c = path.with_suffix(".c")
                        c.write_text(compile_html(text, target="linux"), encoding="utf-8")
                        subprocess.run([GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                        "-fsanitize=undefined", "-fno-sanitize-recover=all",
                                        str(c), "-o", str(path)], capture_output=True, timeout=60, check=True)
                    result = subprocess.run([str(path)], stdin=subprocess.DEVNULL,
                                            capture_output=True, timeout=20, check=False)
                    self.assertEqual((result.returncode, result.stderr), (0, b""))
                    self.assertEqual(result.stdout, expected)

    def test_native(self):
        self.check_programs("native")

    @unittest.skipUnless(GCC, "GCC unavailable")
    def test_c(self):
        self.check_programs("c")


if __name__ == "__main__":
    unittest.main()
