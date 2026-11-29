# M2-UX14 — conservative branch-sensitive work bounds

The 20,000 estimated source-step limit, 16 KiB estimated output limit,
64 loop-iteration cap, array limits, recursion/depth restrictions and
Ring3 report limit are unchanged. These are source-level estimates, not
CPU-cycle or hardware-time bounds.

Previously the compiler added the costs of both arms of an if/else even
though at most one arm executes. The parser now bounds output bytes and
source steps by the maximum of the two arms independently. Sequential
statements still add; loops multiply the bound by the declared maximum;
while guards and for index bindings retain their work charges. The main
code generator counts the maximum arm including typed function calls.
The function call graph retains every syntactic edge, including
zero-iteration and unexecuted branches; recursion and excessive call
depth still fail. After type checking, expanded function costs use the
same structural estimator with direct call costs. Both branches are
always checked, and no early return, break, short circuit or constant
condition is assumed to reduce the estimate.

A second consistency fix evaluates literal integer casts in array indices
according to the existing modulo-width conversion contract, including
signed intermediate casts. For example, u32(4294967296) becomes 0, not
4294967296. A folded index outside the array length fails compilation.
Non-folded expressions and **all** generated reads/writes retain the
runtime checked-index guard. No general arithmetic folding is claimed.

## Evidence and reproduction

- Prior compiler rejected the branch fixture with "function invocation work
  limit exceeded". Its bump function has estimated cost 66; choose has
  worst-case estimated cost 12,803. The same computation executed
  sequentially is still rejected if above the budget.
- Exact 16,384-byte output boundary accepted, 16,448 rejected; both
  branches and invalid nonexecuted branches exercised.
- Linux GCC O0/O2 with undefined-behavior sanitizer: expected outputs
  12,288 and 12,352 for the two modes; literal-cast reads/writes verified.
- Native QEMU tests boot kernel source and run the exact source-attested
  Ring3 image twice for each fixture, requiring expected CPU serial
  output and frame reclamation. Hardware testing is separate.

```sh
python3 -m unittest tests.test_branch_bounds tests.test_arrays -v
python3 scripts/htmlk.py run examples/branch-budget.html
python3 scripts/test_branch_bounds_qemu.py
```

The change is deliberately limited: no relaxed safety cap, no arbitrary
loops, no new syntax, no claim about measured model or human usability.

Additional local evidence: all 54 previously accepted example/target
combinations produced byte-identical C compared with the previous compiler.
Actual Chromium/Pyodide and native CPython matched generated C and diagnostics
on 20/20 fixtures, including new branch and cast acceptance/rejection cases.
QEMU kernel and guarded Ring3 executed all three fixtures (12,288; 12,352;
99), with two runs and frame reclamation per Ring3 image.
