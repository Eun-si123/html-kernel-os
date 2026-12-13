"""Independent oracles for the owner-supplied AI algorithm examples.

Real Linux process output, not kernel boot evidence or a PRNG quality study.
The original Gemini fixtures are retained separately from runnable examples.
"""
from pathlib import Path
import hashlib
import bisect
import random
import zlib
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

from compiler.htmlk import compile_html
from compiler.language import CompileError
from compiler.native_x86 import compile_source
from scripts.htmlk_fmt import format_source

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'examples' / 'algorithms'
ORIGINALS = ROOT / 'tests' / 'fixtures' / 'agent-algorithms'
MASK = (1 << 64) - 1
SEED = 20261212
GAMMA = 0x9E3779B97F4A7C15
MIX1 = 0xBF58476D1CE4E5B9
MIX2 = 0x94D049BB133111EB
HOST = sys.platform.startswith('linux') and platform.machine() == 'x86_64'
GCC = shutil.which('gcc')


def source(name):
    return (EXAMPLES / name).read_text(encoding='utf-8')


def output(lines):
    return ('\n'.join(map(str, lines)) + '\n').encode('utf-8')


def rot(x, k):
    return ((x << k) | (x >> (64 - k))) & MASK


def draws(seed, mix1=MIX1, mix2=MIX2):
    # Reference SplitMix64 and sequential xoshiro256** state updates;
    # unlike the HTMLK example, do not split the transition into functions.
    state = []
    for _ in range(4):
        seed = (seed + GAMMA) & MASK
        z = seed
        z = ((z ^ (z >> 30)) * mix1) & MASK
        z = ((z ^ (z >> 27)) * mix2) & MASK
        state.append(z ^ (z >> 31))
    result = []
    for _ in range(256):
        result.append((rot((state[1] * 5) & MASK, 7) * 9) & MASK)
        t = (state[1] << 17) & MASK
        state[2] ^= state[0]
        state[3] ^= state[1]
        state[1] ^= state[2]
        state[0] ^= state[3]
        state[2] ^= t
        state[3] = rot(state[3], 45)
    return result


def pi_lines(values):
    coords = [v // (1 << 48) for v in values]
    inside = sum(x*x + y*y <= 65535**2 for x, y in zip(coords[::2], coords[1::2]))
    return ['--- Monte Carlo Pi Estimation (128 2D Pairs) ---',
            'Inside Quarter-Circle: ', inside,
            'Estimated Pi * 10000 (Ideal ~31416): ', 40000 * inside // 128]


def xoshiro_lines(seed, values):
    return ['=== HTMLK Xoshiro256** PRNG & Monte Carlo Verification ===',
            'Seed: ', seed, '--- First 8 Generated u64 Values ---', *values[:8],
            '--- Summary Statistics (N = 256) ---',
            'Min u64: ', min(values), 'Max u64: ', max(values),
            'Exact Mean u64: ', sum(values) // len(values),
            'Total 1-bits (out of 16384): ', sum(v.bit_count() for v in values),
            '--- 8-Bin Uniformity Histogram (Expected ~32 each) ---',
            *(sum(v // (1 << 61) == i for v in values) for i in range(8)),
            *pi_lines(values)]


def fibonacci_lines():
    a, b = 0, 1
    seq = []
    for _ in range(10):
        seq.append(a)
        a, b = b, a + b
    return ['HTMLK Native x86-64 Demo: Fibonacci', *seq,
            'Even sum:', sum(v for v in seq if v % 2 == 0)]


def rule30_lines(seed=1337):
    row = [0] * 31
    row[15] = 1
    for i in range(len(row)):
        seed = (seed * 6364136223846793005 + 1442695040888963407) % (1 << 64)
        if seed % 8 == 0:
            row[i] ^= seed // (1 << 63)
    lines = ['=== HTMLK x86_64 Kernel Boot: Rule 30 Entropy Engine ===']
    digest = 0
    for gen in range(8):
        h = sum(v * (1 << i) for i, v in enumerate(row))
        lines.extend(['GEN ', gen, ': ', *('#' if v else '.' for v in row),
                      ' | HASH=', h, '', ''])
        digest = rot(digest, 5) ^ ((h - 3) & MASK)
        row = [row[i - 1] ^ (row[i] | row[(i + 1) % len(row)]) for i in range(len(row))]
    return lines + ['=== Final Kernel Boot Digest: ', digest, ' ===']


class AlgorithmSourceTests(unittest.TestCase):
    def test_all_examples_compile(self):
        for name in ('fibonacci.html', 'rule30.html', 'xoshiro256.html', 'monte-carlo-pi.html',
                     'crc32.html', 'sort-search.html'):
            with self.subTest(name=name):
                text = source(name)
                compile_html(text, target='linux')
                self.assertEqual(compile_source(text).elf[:4], b'\x7fELF')

    def test_preserve_original_fixtures_and_minimal_repairs(self):
        for name, digest in (
            ('rule30-original.html', '518ef328ef0167743218748c00145e8db13319110501309f61a016112f5b54fe'),
            ('xoshiro-original.html', 'adc683a27476aee323afc01574bd97d3bc516b39c4c8a41f3e343546a58128a3'),
        ):
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((ORIGINALS / name).read_bytes()).hexdigest(), digest)
        low = (ORIGINALS / 'rule30-original.html').read_text(encoding='utf-8')
        for compile_fn in (lambda s: compile_html(s, target='linux'), compile_source):
            with self.assertRaisesRegex(CompileError, 'cannot mix u64 and u32'):
                compile_fn(low)
        repaired_low = low.replace('(val << s) | (val >> inv)', '(val << u64(s)) | (val >> u64(inv))')
        self.assertEqual(source('rule30.html'), format_source(repaired_low).text)
        self.assertEqual(compile_html(source('rule30.html'), target='linux'), compile_html(repaired_low, target='linux'))
        high = (ORIGINALS / 'xoshiro-original.html').read_text(encoding='utf-8')
        repaired_high = high.replace('13787849277434843929', str(MIX1)).replace('10723152102259818931', str(MIX2))
        self.assertEqual(source('xoshiro256.html'), format_source(repaired_high).text)
        self.assertEqual(compile_html(source('xoshiro256.html'), target='linux'), compile_html(repaired_high, target='linux'))

    def test_reference_known_values(self):
        self.assertEqual(draws(SEED)[:3], [17009303424486023864, 6341540488162122164, 9500023812584998991])
        self.assertEqual(rule30_lines()[-2], 10238094510509154132)
        self.assertEqual(fibonacci_lines()[-1], 44)


@unittest.skipUnless(HOST, 'generated ELF requires x86-64 Linux')
class AlgorithmExecutionTests(unittest.TestCase):
    def run_binary(self, path):
        result = subprocess.run([str(path)], stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=False)
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        return result.stdout

    def native(self, text):
        with tempfile.TemporaryDirectory(prefix='htmlk-algorithm-') as directory:
            path = Path(directory) / 'program'
            compile_source(text).write(path)
            return self.run_binary(path)

    def via_c(self, text):
        with tempfile.TemporaryDirectory(prefix='htmlk-algorithm-c-') as directory:
            path = Path(directory) / 'program'
            c = path.with_suffix('.c')
            c.write_text(compile_html(text, target='linux'), encoding='utf-8')
            subprocess.run([GCC, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(path)], capture_output=True, timeout=60, check=True)
            return self.run_binary(path)

    def cases(self):
        values = draws(SEED)
        return [('fibonacci.html', fibonacci_lines()), ('rule30.html', rule30_lines()),
                ('xoshiro256.html', xoshiro_lines(SEED, values)), ('monte-carlo-pi.html', pi_lines(values))]

    def test_native_exact_stdout(self):
        for name, expected in self.cases():
            with self.subTest(name=name):
                self.assertEqual(self.native(source(name)), output(expected))

    @unittest.skipUnless(GCC, 'GCC reference backend unavailable')
    def test_gcc_exact_stdout(self):
        for name, expected in self.cases():
            with self.subTest(name=name):
                self.assertEqual(self.via_c(source(name)), output(expected))

    def test_all_draws_and_changed_seed(self):
        text = source('xoshiro256.html')
        anchor = '<let name="r" type="u64" value="xoshiro_out(s1)"/>'
        self.assertEqual(text.count(anchor), 1)
        for seed in (SEED, 0, MASK):
            with self.subTest(seed=seed):
                variant = text.replace('name="seed" type="u64" value="20261212"', f'name="seed" type="u64" value="{seed}"')
                values = draws(seed)
                expected = xoshiro_lines(seed, values)
                self.assertEqual(self.native(variant), output(expected))
                instrumented = variant.replace(anchor, anchor + '<print value="r"/>')
                self.assertEqual(self.native(instrumented), output(expected[:3] + values + expected[3:]))

    def test_bounded_algorithm_ports(self):
        """Vary input literals without changing the algorithm under test."""
        rng = random.Random(20261214)
        crc_cases = [b"123456789", b"", b"\x00", b"\xff", bytes(range(64)),
                     bytes([255]) * 64, bytes(rng.randrange(256) for _ in range(63)),
                     bytes(rng.randrange(256) for _ in range(64))]
        for data in crc_cases:
            with self.subTest(algorithm="crc32", data=data.hex()):
                text = source("crc32.html")
                original = '<array name="data" type="u32" values="49, 50, 51, 52, 53, 54, 55, 56, 57"/>'
                self.assertEqual(text.count(original), 1)
                values = ", ".join(map(str, data or b"\x00"))
                variant = text.replace(original, f'<array name="data" type="u32" values="{values}"/>')
                variant = variant.replace('<let name="length" value="9"/>',
                                          f'<let name="length" value="{len(data)}"/>')
                expected = output([zlib.crc32(data)])
                self.assertEqual(self.native(variant), expected)
                if GCC:
                    self.assertEqual(self.via_c(variant), expected)

        sort_cases = [
            ([9, 0, 5, 3, 5, MASK, 2, 1], [0, 5, 6, MASK]),
            ([], [0, MASK]),
            ([MASK], [0, MASK]),
            (list(range(31, -1, -1)), [0, 1, 15, 16, 30, 31, 32, MASK]),
            (list(range(32)), [0, 31, 32]),
            ([7] * 32, [0, 6, 7, 8, MASK]),
            ([0, MASK] * 16, [0, 1, MASK - 1, MASK]),
            ([rng.randrange(1 << 64) for _ in range(32)], []),
        ]
        for _ in range(4):
            items = [rng.randrange(16) for _ in range(rng.randrange(2, 33))]
            sort_cases.append((items, [items[0], items[-1], 0, 15, 16, MASK]))
        for items, queries in sort_cases:
            with self.subTest(algorithm="sort-search", items=items, queries=queries):
                text = source("sort-search.html")
                replacements = {
                    '<array name="items" values="9, 0, 5, 3, 5, 18446744073709551615, 2, 1"/>':
                        '<array name="items" values="' + ", ".join(map(str, items or [0])) + '"/>',
                    '<let name="length" value="8"/>': f'<let name="length" value="{len(items)}"/>',
                    '<array name="queries" values="0, 5, 6, 18446744073709551615"/>':
                        '<array name="queries" values="' + ", ".join(map(str, queries or [0])) + '"/>',
                    '<let name="query_count" value="4"/>':
                        f'<let name="query_count" value="{len(queries)}"/>',
                }
                for old, new in replacements.items():
                    self.assertEqual(text.count(old), 1)
                    text = text.replace(old, new)
                ordered = sorted(items)
                results = []
                for query in queries:
                    index = bisect.bisect_left(ordered, query)
                    results.append(index if index < len(ordered) and ordered[index] == query
                                   else len(ordered))
                expected = output(ordered + results) if ordered or results else b""
                self.assertEqual(self.native(text), expected)
                if GCC:
                    self.assertEqual(self.via_c(text), expected)

    def test_original_high_compiles_but_is_not_standard_splitmix(self):
        text = (ORIGINALS / 'xoshiro-original.html').read_text(encoding='utf-8')
        actual = self.native(text)
        original = draws(SEED, 13787849277434843929, 10723152102259818931)
        self.assertEqual(actual, output(xoshiro_lines(SEED, original)))
        self.assertNotEqual(actual, output(xoshiro_lines(SEED, draws(SEED))))

    def test_rule30_changed_seed(self):
        text = source('rule30.html')
        changed = text.replace('name="seed" type="u64" value="1337"', 'name="seed" type="u64" value="42"')
        self.assertNotEqual(rule30_lines(42), rule30_lines())
        self.assertEqual(self.native(changed), output(rule30_lines(42)))


if __name__ == '__main__':
    unittest.main()
