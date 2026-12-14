"""Independent shortest-path and priority-queue oracles."""
from collections import deque
import heapq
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

ROOT = Path(__file__).resolve().parents[1] / "examples" / "algorithms"
HOST = sys.platform.startswith("linux") and platform.machine() == "x86_64"
GCC = shutil.which("gcc")
MASK = (1 << 64) - 1


def source(name):
    return (ROOT / (name + ".html")).read_text(encoding="utf-8")


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise AssertionError("example input declaration changed: " + old)
    return text.replace(old, new)


def output(values):
    return "".join(f"{v}\n" for v in values).encode("ascii")


def graph_cases():
    rng = random.Random(20261214)
    rows = [
        [6, 8, 24, 32, 32, 64, 0, 0],
        [0] * 8,
        [255] * 8,
        [1 << ((i + 1) % 8) for i in range(8)],
        [1 << i for i in range(8)],
        [1 << (i + 1) if i < 7 else 0 for i in range(8)],
        [0, 1, 2, 4, 8, 16, 32, 64],
    ] + [[rng.randrange(256) for _ in range(8)] for _ in range(8)]
    for graph in rows:
        # All sources for the directed, disconnected, cyclic, and random cases.
        for start in range(8):
            text = replace_once(source("graph-bfs"),
                                '<array name="edges" values="6, 8, 24, 32, 32, 64, 0, 0"/>',
                                '<array name="edges" values="' + ", ".join(map(str, graph)) + '"/>')
            text = replace_once(text, '<let name="start" value="0"/>',
                                f'<let name="start" value="{start}"/>')
            # Python adjacency lists and deque independently determine BFS order.
            neighbors = [[v for v in range(8) if mask & (1 << v)] for mask in graph]
            distance = {start: 0}
            todo = deque([start])
            order = []
            while todo:
                u = todo.popleft()
                order.append(u)
                for v in neighbors[u]:
                    if v not in distance:
                        distance[v] = distance[u] + 1
                        todo.append(v)
            yield (graph, start), text, output([len(order), *(distance.get(v, 8) for v in range(8)), *order])


def heap_cases():
    rng = random.Random(20261214)
    inputs = [
        [9, 0, 5, 3, 5, MASK, 2, 1], [], [0], [MASK],
        list(range(16)), list(range(15, -1, -1)), [MASK] * 16,
        [0, MASK] * 8, [3] * 16, [2, 1], [1, 2],
    ]
    for n in range(1, 17):
        inputs.append([rng.randrange(1 << 64) for _ in range(n)])
        inputs.append([rng.randrange(4) for _ in range(n)])
    for values in inputs:
        text = replace_once(source("min-heap"),
                            '<array name="input" values="9, 0, 5, 3, 5, 18446744073709551615, 2, 1"/>',
                            '<array name="input" values="' + ", ".join(map(str, values or [0])) + '"/>')
        text = replace_once(text, '<let name="length" value="8"/>',
                            f'<let name="length" value="{len(values)}"/>')
        heap = []
        for key in values:
            heapq.heappush(heap, key)
        ordered = [heapq.heappop(heap) for _ in range(len(heap))]
        assert ordered == sorted(values)
        yield values, text, output([len(values), *ordered, len(heap)])


class SourceTests(unittest.TestCase):
    def test_fixed_examples_compile(self):
        for name in ("graph-bfs", "min-heap"):
            self.assertEqual(compile_source(source(name)).elf[:4], b"\x7fELF")
            self.assertTrue(compile_html(source(name), target="linux"))

    def test_known_results(self):
        self.assertEqual(next(graph_cases())[2], output([7, 0, 1, 1, 2, 2, 3, 4, 8, 0, 1, 2, 3, 4, 5, 6]))
        self.assertEqual(next(heap_cases())[2], output([8, 0, 1, 2, 3, 5, 5, 9, MASK, 0]))


@unittest.skipUnless(HOST, "executes Linux x86-64 ELF")
class ExecutionTests(unittest.TestCase):
    def check_cases(self, cases, native):
        for label, text, expected in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                exe = Path(tmp) / "app"
                if native:
                    compile_source(text).write(exe)
                else:
                    c = exe.with_suffix(".c")
                    c.write_text(compile_html(text, target="linux"), encoding="utf-8")
                    subprocess.run([GCC, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                    "-fsanitize=undefined", "-fno-sanitize-recover=all",
                                    str(c), "-o", str(exe)], capture_output=True, check=True, timeout=60)
                p = subprocess.run([str(exe)], stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=10)
                self.assertEqual((p.returncode, p.stdout, p.stderr), (0, expected, b""))

    def test_graph_native(self):
        self.check_cases(graph_cases(), True)

    @unittest.skipUnless(GCC, "GCC unavailable")
    def test_graph_c(self):
        self.check_cases(graph_cases(), False)

    def test_heap_native(self):
        self.check_cases(heap_cases(), True)

    @unittest.skipUnless(GCC, "GCC unavailable")
    def test_heap_c(self):
        self.check_cases(heap_cases(), False)
