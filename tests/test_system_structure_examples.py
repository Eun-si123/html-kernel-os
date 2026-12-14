"""Independent reference models for bounded system data structures."""
from collections import deque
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
DEFAULTS = {
    "hash-table": {"ops": [1,1,1,2,1,2,2], "keys": [0,8,16,8,8,8,24],
                   "values": [10,20,30,0,99,0,0]},
    "ring-buffer": {"ops": [1,1,2,1,2,2,2], "values": [10,20,0,30,0,0,0]},
    "memory-pool": {"ops": [1,1,3,2,2,1,3,3,4,3],
                    "args": [0,0,8,8,8,0,8,16,16,16],
                    "values": [11,22,0,0,0,33,0,0,44,0]},
}


def source(name, columns):
    text = (ROOT / (name + ".html")).read_text(encoding="utf-8")
    length = len(columns["ops"])
    assert set(columns) == set(DEFAULTS[name])
    for key, old in DEFAULTS[name].items():
        assert len(columns[key]) == length
        before = f'<array name="{key}" values="' + ", ".join(map(str, old)) + '"/>'
        after = f'<array name="{key}" values="' + ", ".join(map(str, columns[key] or [0])) + '"/>'
        assert text.count(before) == 1
        text = text.replace(before, after)
    before = f'<let name="length" value="{len(DEFAULTS[name]["ops"])}"/>'
    assert text.count(before) == 1
    return text.replace(before, f'<let name="length" value="{length}"/>')


def hash_reference(c):
    table = {}
    out = []
    for op, key, val in zip(c["ops"], c["keys"], c["values"]):
        result = 0
        if op == 1:
            if key in table or len(table) < 8:
                table[key] = val
                status = 0
            else:
                status = 2
        elif op == 2:
            status = 0 if key in table else 1
            result = table.get(key, 0)
        else:
            status = 3
        out.extend((status, result))
    return out + [len(table)]


def ring_reference(c):
    q = deque()
    out = []
    for op, value in zip(c["ops"], c["values"]):
        result = 0
        if op == 1:
            status = 2 if len(q) == 8 else 0
            if status == 0:
                q.append(value)
        elif op == 2:
            status = 0 if q else 1
            if status == 0:
                result = q.popleft()
        else:
            status = 3
        out.extend((status, result))
    return out + [len(q), *q]


def pool_reference(c):
    # Model handles as dictionary keys; keep independent slot histories.
    active = {}
    generations = [0] * 8
    out = []
    for op, handle, value in zip(c["ops"], c["args"], c["values"]):
        result = 0
        if op == 1:
            taken = {h % 8 for h in active}
            free = [i for i in range(8) if i not in taken]
            status = 2
            if free:
                slot = free[0]
                generations[slot] += 1
                result = 8 * generations[slot] + slot
                active[result] = value
                status = 0
        elif op not in (2, 3, 4):
            status = 3
        elif handle not in active:
            status = 1
        else:
            status = 0
            if op == 2:
                del active[handle]
            elif op == 3:
                result = active[handle]
            else:
                active[handle] = value
        out.extend((status, result))
    out.append(len(active))
    for slot, gen in enumerate(generations):
        h = gen * 8 + slot
        out.extend((int(h in active), gen, active.get(h, 0)))
    return out


def cases(name):
    rng = random.Random(20261214)
    yield DEFAULTS[name]
    yield {k: [] for k in DEFAULTS[name]}
    if name == "hash-table":
        # Eight colliding keys, overflow, update on full table, miss.
        rows = [(1, k, k+1) for k in range(7, 64, 8)]
        rows += [(1, 71, 88), (1, 7, MASK), (2, 7, 0), (2, 71, 0),
                 (2, 63, 0), (3, 0, 0)]
        yield dict(zip(("ops","keys","values"), map(list, zip(*rows))))
        yield {"ops":[1,1,2,2], "keys":[0,MASK,0,MASK], "values":[MASK,0,0,0]}
        for _ in range(24):
            n = rng.randrange(1,33)
            yield {"ops":[rng.choice((1,1,2,3)) for _ in range(n)],
                   "keys":[rng.choice([0,MASK,*range(7,80,8)]) for _ in range(n)],
                   "values":[rng.randrange(1<<64) for _ in range(n)]}
    elif name == "ring-buffer":
        yield {"ops":[1]*9+[2]*5+[1]*5+[2]*10+[9],
               "values":list(range(30))}
        yield {"ops":[1,2]*32,"values":[MASK,0]*32}
        for _ in range(24):
            n = rng.randrange(1,65)
            yield {"ops":[rng.choice((1,1,2,2,9)) for _ in range(n)],
                   "values":[rng.randrange(1<<64) for _ in range(n)]}
    else:
        rows = [(1,0,i) for i in range(9)] + [(2,8,0),(2,8,0),(1,0,MASK),
                (3,8,0),(4,8,99),(3,16,0),(4,16,7),(3,16,0),(2,16,0),
                (3,16,0),(3,0,0),(3,MASK,0),(9,0,0)]
        yield dict(zip(("ops","args","values"),map(list,zip(*rows))))
        yield {"ops":[1,2]*16, "args":[v for gen in range(1,17) for v in (0,8*gen)],
               "values":[MASK,0]*16}
        for _ in range(24):
            n = rng.randrange(1,33)
            yield {"ops":[rng.choice((1,1,2,3,4,9)) for _ in range(n)],
                   "args":[rng.choice([0,MASK,*range(8,41)]) for _ in range(n)],
                   "values":[rng.randrange(1<<64) for _ in range(n)]}


REFERENCES = {"hash-table":hash_reference, "ring-buffer":ring_reference,
              "memory-pool":pool_reference}


class ModelTests(unittest.TestCase):
    def test_default_known_results(self):
        self.assertEqual(hash_reference(DEFAULTS["hash-table"]),
                         [0,0,0,0,0,0,0,20,0,0,0,99,1,0,3])
        self.assertEqual(ring_reference(DEFAULTS["ring-buffer"]),
                         [0,0,0,0,0,10,0,0,0,20,0,30,1,0,0])
        pool = pool_reference(DEFAULTS["memory-pool"])
        self.assertEqual(pool[:21], [0,8,0,9,0,11,0,0,1,0,0,16,1,0,0,33,0,0,0,44,2])
        self.assertEqual(pool[21:], [1,2,44,1,1,22]+[0]*18)

    def test_compile_defaults(self):
        for name, c in DEFAULTS.items():
            text = source(name,c)
            self.assertEqual(compile_source(text).elf[:4], b"\x7fELF")
            self.assertTrue(compile_html(text,target="linux"))


@unittest.skipUnless(HOST, "executes Linux x86-64 ELF")
class ExecutionTests(unittest.TestCase):
    def check(self,name,native):
        for i,c in enumerate(cases(name)):
            with self.subTest(case=i), tempfile.TemporaryDirectory() as tmp:
                text = source(name,c)
                expected = "".join(f"{v}\n" for v in REFERENCES[name](c)).encode("ascii")
                exe = Path(tmp)/"app"
                if native:
                    compile_source(text).write(exe)
                else:
                    src = exe.with_suffix(".c")
                    src.write_text(compile_html(text,target="linux"),encoding="utf-8")
                    subprocess.run([GCC,"-std=c11","-O2","-Wall","-Wextra","-Werror",
                                    "-fsanitize=undefined","-fno-sanitize-recover=all",
                                    str(src),"-o",str(exe)],check=True,capture_output=True,timeout=60)
                p = subprocess.run([str(exe)],stdin=subprocess.DEVNULL,capture_output=True,timeout=10)
                self.assertEqual((p.returncode,p.stdout,p.stderr),(0,expected,b""))

    def test_hash_native(self): self.check("hash-table",True)
    def test_ring_native(self): self.check("ring-buffer",True)
    def test_pool_native(self): self.check("memory-pool",True)

    @unittest.skipUnless(GCC,"GCC unavailable")
    def test_hash_c(self): self.check("hash-table",False)

    @unittest.skipUnless(GCC,"GCC unavailable")
    def test_ring_c(self): self.check("ring-buffer",False)

    @unittest.skipUnless(GCC,"GCC unavailable")
    def test_pool_c(self): self.check("memory-pool",False)
