#!/usr/bin/env python3
"""Frame-order differential: the N2.16 placement must be unobservable.

N2.16 changes only ``where in the frame`` a block lives, so two things must hold
for every program: the same source built with the weighted order and with the
source order (the layout pass off) must print the same bytes, report the same
stderr and exit with the same status -- including the bounds fault -- and the
weighted order must never emit more ``.text`` than N2.15's size-only order on the
same program.

The run is refused if it was vacuous: nothing may be compared, and at least one
generated program must end in the bounds fault, so a case where both layouts
accept an out-of-range index cannot pass as agreement.

The generator builds bounded programs that the fixed example corpus does not
cover: one to three arrays of sizes 1..40, one to eight scalars (some of them
re-written inside a loop, so a register home is not enough for all of them),
dynamic array indexes, and one out-of-range index in about one case in seven so
the fault path is exercised too. It is a fixed-seed, repository-owned fixture:
nothing here runs user input, and a mismatch is printed with the seed needed to
reproduce it.

This needs no C compiler, so it runs on any x86-64 Linux host; the C-backend
differential in ``scripts/test_native_fuzz.py`` covers the emitter as a whole and
runs in CI where ``gcc`` exists.
"""
from __future__ import annotations

import argparse
import platform
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import compiler.native_x86 as native  # noqa: E402
from compiler.language import CompileError  # noqa: E402

TIMEOUT = 30
SIZES = (1, 2, 3, 4, 8, 16, 17, 31, 40)


def program(rng: random.Random) -> str:
    """One bounded program: arrays, scalars, dynamic indexes, one hot path."""
    parts = ['<program><function name="mix" params="x:u64, y:u64" returns="u64">']
    arrays = []
    for index in range(rng.randint(1, 3)):
        name = f"arr{index}"
        length = rng.choice(SIZES)
        arrays.append((name, length))
        parts.append(f'<array name="{name}" type="u64" length="{length}"/>')
    scalars = []
    for index in range(rng.randint(1, 8)):
        name = f"s{index}"
        scalars.append(name)
        parts.append(f'<let name="{name}" type="u64" value="x + {index}"/>')
        if index % 3 == 2:
            # Re-written in a loop: two reads plus the initial store, so the
            # scalar needs a slot even where a register home exists.
            parts.append(f'<repeat times="3"><set name="{name}" '
                         f'value="{name} * 3 + y"/></repeat>')
    parts.append('<let name="acc" type="u64" value="0"/>')
    for step in range(rng.randint(3, 9)):
        name, length = rng.choice(arrays)
        if rng.random() < 0.6:
            parts.append(f'<let name="i{step}" type="u64" '
                         f'value="(x + {step} * 7) % {length}"/>')
            parts.append(f'<store name="{name}" index="i{step}" '
                         f'value="{rng.choice(scalars)} + {step}"/>')
            parts.append(f'<set name="acc" value="acc + {name}[i{step}]"/>')
        else:
            # One case in seven indexes past the end, which is the fault arm.
            offset = (f"(y + {step}) % {length}" if rng.random() < 0.85
                      else f"{length} + {step}")
            parts.append(f'<let name="i{step}" type="u64" value="{offset}"/>')
            parts.append(f'<set name="acc" value="acc + {name}[i{step}]"/>')
    parts.append(f'<return value="acc + {" + ".join(scalars)}"/>')
    parts.append('</function><main><print value="mix(5, 9)"/></main></program>')
    return "".join(parts)


def build(source: str, variant: str):
    """Compile one program under the weighted, source or size-only order."""
    real_frame = native._make_frame
    real_order = native._weighted_block_order

    def source_order(*arguments, **keywords):
        keywords["compact_layout"] = False
        return real_frame(*arguments, **keywords)

    def size_order(blocks, weights):
        return sorted(blocks, key=lambda block: block[0])

    if variant == "source":
        native._make_frame = source_order
    elif variant == "size":
        native._weighted_block_order = size_order
    try:
        return native.compile_source(source)
    finally:
        native._make_frame = real_frame
        native._weighted_block_order = real_order


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=200)
    parser.add_argument("--seed", type=int, default=20261217)
    args = parser.parse_args(argv)
    if not (sys.platform.startswith("linux") and platform.machine() == "x86_64"):
        parser.error("requires x86-64 Linux")
    if not 1 <= args.cases <= 2000:
        parser.error("--cases must be 1..2000")

    rng = random.Random(args.seed)
    compared = refused = faults = 0
    smaller = larger = 0
    totals = {"weighted": 0, "size": 0, "source": 0}
    failures = []
    with tempfile.TemporaryDirectory(prefix="htmlk-frame-order-") as directory:
        work = Path(directory)
        for variant in totals:
            (work / variant).mkdir()
        for index in range(args.cases):
            source = program(rng)
            try:
                images = {variant: build(source, variant) for variant in totals}
            except CompileError:
                refused += 1
                continue
            for variant, image in images.items():
                totals[variant] += len(image.text)
                image.write(work / variant / "program")
            if len(images["weighted"].text) < len(images["size"].text):
                smaller += 1
            elif len(images["weighted"].text) > len(images["size"].text):
                larger += 1
            results = {}
            for variant in ("weighted", "source"):
                done = subprocess.run([str(work / variant / "program")],
                                      capture_output=True, timeout=TIMEOUT)
                results[variant] = (done.returncode, done.stdout, done.stderr)
            compared += 1
            faults += results["weighted"][0] != 0
            if results["weighted"] != results["source"]:
                failures.append((index, source, results))
    print(f"cases={args.cases} seed={args.seed} refused={refused} compared={compared} "
          f"faults={faults} mismatches={len(failures)}")
    print(f"text bytes weighted={totals['weighted']} size-only={totals['size']} "
          f"source-order={totals['source']}; weighted smaller than size-only in "
          f"{smaller} programs, larger in {larger}")
    for index, source, results in failures[:3]:
        print(f"\ncase {index} differs between layouts:\n{source}")
        print(f"  weighted: {results['weighted']}")
        print(f"  source:   {results['source']}")
    if failures:
        print("\nFAIL: the frame layout changed an observable result")
        return 1
    if larger:
        print("\nFAIL: the weighted order grew a program against the size-only order")
        return 1
    if compared == 0 or faults == 0:
        # A run where nothing executed, or where no generated index went out of
        # range, would agree trivially; both arms have to have happened.
        print("\nFAIL: the run was vacuous (no executed program or no bounds fault)")
        return 1
    print("\nPASS: both layouts agree and the weighted order never grows a program")
    return 0


if __name__ == "__main__":
    sys.exit(main())
