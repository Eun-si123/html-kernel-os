# Bounded virtual CPU in HTMLK

[tiny-cpu.html](tiny-cpu.html) is a small, deliberately custom instruction
interpreter, not an x86 emulator, hardware CPU, or operating system.
It executes at most 64 instructions over four zero-initialized u64
registers and sixteen zero-initialized u64 memory cells. The example
takes a compile-time array of instruction words (up to 32 in this
example's input contract), with a matching logical length. A logical
empty program uses one dummy backing element. Code is never modified.

## Instruction encoding

Each instruction is a 16-bit unsigned word: high nibble opcode,
next nibble destination/condition register A, low byte immediate or
a source-register nibble B followed by a zero reserved nibble.

| Opcode | Instruction | Semantics |
| --- | --- | --- |
| 0 | HALT | Word must be exactly zero. |
| 1 | LDI A, imm | Load unsigned eight-bit immediate. |
| 2 | ADD A, B | A = A + B modulo 2^64. |
| 3 | SUB A, B | A = A - B modulo 2^64. |
| 4 | LOAD A, addr | Read memory cell addr into A. |
| 5 | STORE A, addr | Write A to memory cell addr. |
| 6 | JNZ A, target | Jump to instruction index target if A is nonzero. |
| 7 | XOR A, B | Bitwise exclusive OR. |

All operands are validated before the instruction can modify registers
or memory. Jump targets are checked even for untaken branches.
Memory addresses must be 0..15, register indices 0..3, and jump
targets inside the logical program. Invalid words are not truncated.
The program counter and step count advance for every fetched word,
including HALT or a rejected instruction; a fetch beyond logical
length does not count. After 64 fetched instructions, HALT or a fault
on the final step wins over fuel exhaustion. Otherwise the interpreter
stops at the bound.

## Output and reproducibility

The program prints the guest status, fetched instruction count,
program counter, four register values, and sixteen memory values,
one integer per line. Guest status values are 0 (halt), 1 (invalid
fetch), 2 (invalid instruction word), 3 (invalid operand), and
4 (fuel exhausted). These are guest results, not host exit codes.

The default program sums integers from five down to one, stores 15
in memory cell zero, reloads it into register three, and halts.
Expected status/steps/PC are 0/21/9; registers are 0, 15, 1, 15.

```sh
python3 scripts/htmlk.py run examples/algorithms/tiny-cpu.html --native
python3 scripts/htmlk.py run examples/algorithms/tiny-cpu.html
python3 -m unittest tests.test_tiny_cpu_example -v
```

Tests execute 24 directed programs (including malformed encodings,
unsigned wraparound, invalid memory/jump operands, empty code, and
64-instruction boundaries) and 24 seeded straight-line programs
against an independently implemented Python interpreter. All 23
output integers must match on both actual Linux execution routes;
the generated-C route also enables GCC undefined-behavior checks.
This is 96 program/backend executions when both toolchains are present.
The program demonstrates existing language features and does not
change the compiler, expand language limits, establish sandbox
security, or claim QEMU, browser, or physical hardware validation.
