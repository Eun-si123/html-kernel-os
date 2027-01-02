"""Native integer widths and overflow-safe signed helper emission.

The runtime is x86-64 C11. No signed overflow is performed in generated C:
arithmetic happens through unsigned bit patterns, then maps back into a
signed range with a fully defined conversion (including INT_MIN).

This module also holds the full-program bounds and Linux recursion budget
analyses re-exported by ``language.py``; keeping them here keeps that canonical
module under the 128 KiB browser cap.
"""
import ast
import functools
import re
import sys
from types import SimpleNamespace
INTEGER_TYPES = ("u32", "u64", "i32", "i64")
INTEGER_TYPE_SET = frozenset(INTEGER_TYPES)
#: The condition type. It is not an integer (no arithmetic, no width), but its
#: canonical form is one 8-byte slot holding 1 (true) or 0 (false) — the same
#: slot a struct field uses — so generated C, the typed IR, the direct machine
#: code and the browser lay out the same bytes and agree by construction.
BOOLEAN_TYPE = "bool"
UNSIGNED_TYPES = frozenset(("u32", "u64"))
SIGNED_TYPES = frozenset(("i32", "i64"))
#: A <function returns="void"> produces no value; only <call> invokes it.
VOID_TYPE = "void"
#: Linux has six System V integer argument registers (rdi, rsi, rdx, rcx, r8, r9).
MAX_LINUX_FUNCTION_ARGS = 6
#: Element nesting depth (open tags) on Kernel and Ring3.
MAX_NESTING = 16
#: Linux-target ceilings (owner decision, 2026-12-31): a Linux program is an
#: ordinary process, so the small Kernel/Ring3 counts in language.py do not
#: apply to it. These are generous compiler-resource ceilings that keep the
#: Python frontend and both backends bounded on hostile input, each with its
#: own located diagnostic. Real memory limits stay real: top-level arrays share
#: a static .bss budget, and frames are checked against stack budgets.
MAX_LINUX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_LINUX_NODES = 1_000_000
MAX_LINUX_NESTING = 64
MAX_LINUX_STRUCTS = 65536
MAX_LINUX_STRUCT_FIELDS = 4096
MAX_LINUX_STRUCT_DEPTH = 32
MAX_LINUX_SWITCH_CASES = 4096
MAX_LINUX_FUNCTIONS = 65536
MAX_LINUX_FUNCTION_DEPTH = 4096
MAX_LINUX_PRINT_TEXT_BYTES = 1048576
#: Static storage (.bss) for all top-level Linux arrays together (each element
#: is one 8-byte slot): 1 GiB keeps every element reachable with the direct
#: backend's RIP-relative disp32.
MAX_LINUX_STATIC_BYTES = 1 << 30
MAX_LINUX_ARRAY_LENGTH = MAX_LINUX_STATIC_BYTES // 8
#: Arrays in a function, a nested block or of struct elements live on the stack.
MAX_LINUX_LOCAL_ARRAY_LENGTH = 65536
#: Every frame on the deepest non-recursive call path from <main> together
#: (each recursive function counts one frame; its depth uses the 4 MiB
#: MAX_STACK_BUDGET). 2 MiB + 4 MiB stays inside the usual 8 MiB stack rlimit.
MAX_LINUX_CHAIN_STACK = 2 * 1024 * 1024
#: A long <elseif>/<switch> chain lowers to nested <if>/<else>, and every pass
#: walks it recursively. Compiler entry points raise Python's recursion limit
#: to this value (Python 3.12 frames live on the heap; its separate C guard
#: still raises RecursionError) and turn any RecursionError into one located
#: CompileError instead of a crash. Not raised under Pyodide.
COMPILER_RECURSION_LIMIT = 30000
DEEP_NESTING_ERROR = ("line 1, column 1: program nests too deeply for the compiler "
                      "(a very long <elseif>/<switch> chain, element nesting or "
                      "call chain); split the work into smaller functions")
#: One message per array misread, shared by the C half and the typed IR so a
#: declared scalar/struct is not reported as an undeclared array (F3).
NOT_AN_ARRAY_READ = ("variable {name!r} is not an array; only an <array> element "
                     "or a bytes byte can be read with [index]")
NOT_AN_ARRAY_STORE = ("variable {name!r} is not an array; <store> writes one "
                      "element of an <array> or one byte of a bytes buffer")


def deep_recursion(func):
    """Run a compiler entry point under COMPILER_RECURSION_LIMIT (see above)."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        old = sys.getrecursionlimit()
        limit = COMPILER_RECURSION_LIMIT
        raise_limit = sys.platform != "emscripten" and old < limit
        if raise_limit:
            sys.setrecursionlimit(limit)
        try:
            return func(*args, **kwargs)
        except RecursionError:
            raise _language_module().CompileError(DEEP_NESTING_ERROR) from None
        finally:
            if raise_limit:
                sys.setrecursionlimit(old)
    return wrapper


def linux_limit(target, bounded, linux):
    """The Kernel/Ring3 count, or the generous Linux ceiling."""
    return linux if target == "linux" else bounded


def literal_unary_value(item) -> int | None:
    """Exact integer value of a literal-only chain of unary + and -, or None.

    ``-(-1)`` is +1 and ``-(-(-1))`` is -1: the sign folds over the integer
    literal before any target width is chosen, so the range check and the
    INT64_MIN spelling happen once at emission. Only an integer ``ast.Constant``
    at the bottom of the unary chain qualifies; any variable or arithmetic
    expression returns None and keeps the existing signed-value path.
    """
    sign = 1
    while isinstance(item, ast.UnaryOp) and isinstance(item.op, (ast.USub, ast.UAdd)):
        if isinstance(item.op, ast.USub):
            sign = -sign
        item = item.operand
    if isinstance(item, ast.Constant) and type(item.value) is int:
        return sign * item.value
    return None


def source_size_limit(target):
    return MAX_LINUX_SOURCE_BYTES if target == "linux" else _language_module().MAX_SOURCE_BYTES


def linux_stack_array_error(limit, size):
    return ("array length inside a function, a nested block or of struct elements "
            f"must be between 1 and {limit} (got {size!r}) because it lives on the "
            "stack; a top-level numeric Linux <array> in <main> is static storage "
            f"and may hold up to {MAX_LINUX_ARRAY_LENGTH} elements")


def linux_static_error(total):
    return (f"top-level Linux arrays need {total} bytes of static storage in total, "
            f"over the {MAX_LINUX_STATIC_BYTES}-byte (1 GiB) static budget; each "
            "element takes 8 bytes")
CALL_STATEMENT_ERROR = '<call> takes one function call expression: <call value="fn(a, b)"/>'
VOID_VALUE_ERROR = ("function {name!r} returns void and has no value; call it with "
                    '<call value="{name}(...)"/>')
STRUCT_CALL_STATEMENT_ERROR = ('a struct-returning function produces a value; bind it '
                               'with <let name="p" type="StructName" value="make(...)"/>')
VOID_RETURN_ERROR = ('a returns="void" function has no value to return; write a bare '
                     '<return/> to return early, or omit it at the end')
RETURN_VALUE_REQUIRED_ERROR = ('a function that returns a value must return one: write '
                               '<return value="..."/>; only a returns="void" function '
                               'takes a bare <return/>')
#: Optional stream="stdout|stderr" on <print> (stderr is Linux only).
PRINT_STREAM_ERROR = 'stream must be "stdout" or "stderr" (got {value!r})'
PRINT_STREAM_LINUX_ONLY = 'stream="stderr" is only supported on the Linux target'
#: <halt code="0..255"/> is accepted on Linux and the Ring3 user target.
HALT_CODE_TARGET_ERROR = ('halt code is only valid on the Linux and native Ring3 user '
                          'targets')
#: A canonical decimal literal 0..255 in <halt code="..."/>. Anything else is a
#: Linux u64 expression whose evaluated low 8 bits (v mod 256) are the status.
HALT_CODE_LITERAL_ERROR = (
    "halt code must be a decimal integer between 0 and 255 (got {value}); "
    "on Linux pass a u64 expression to exit with its low 8 bits (v mod 256)")


def halt_code_literal(value: str) -> bool:
    """True when ``value`` is the legacy decimal <halt code="N"/> literal."""
    return bool(value.isascii() and value.isdecimal() and len(value) <= 3
                and 0 <= int(value) <= 255)


def width(name: str) -> int:
    return 32 if name.endswith("32") else 64


def c_type(name: str) -> str:
    if name == BOOLEAN_TYPE:
        return "uint64_t"  # one canonical 8-byte slot, never a C _Bool copy
    return ("int" if name.startswith("i") else "uint") + str(width(name)) + "_t"


def literal_macro(name: str) -> str:
    return ("INT" if name.startswith("i") else "UINT") + str(width(name)) + "_C"


def c_helpers() -> list[str]:
    result = [
        # An unsigned-to-signed narrowing cast with an out-of-range value is
        # implementation-defined in C11. Use a range-safe conversion instead.
        "static inline int32_t htmlk_from_bits_i32(uint32_t x) {",
        "  if (x <= INT32_MAX) return (int32_t)x;",
        "  return -INT32_C(1) - (int32_t)(UINT32_MAX - x);",
        "}",
        "static inline int64_t htmlk_from_bits_i64(uint64_t x) {",
        "  if (x <= INT64_MAX) return (int64_t)x;",
        "  return -INT64_C(1) - (int64_t)(UINT64_MAX - x);",
        "}",
    ]
    for kind in ("i32", "i64"):
        size = width(kind)
        result.extend([
            f"static inline {c_type(kind)} htmlk_add_{kind}({c_type(kind)} a, {c_type(kind)} b) {{",
            f"  return htmlk_from_bits_{kind}((uint{size}_t)a + (uint{size}_t)b);",
            "}",
            f"static inline {c_type(kind)} htmlk_sub_{kind}({c_type(kind)} a, {c_type(kind)} b) {{",
            f"  return htmlk_from_bits_{kind}((uint{size}_t)a - (uint{size}_t)b);",
            "}",
            f"static inline {c_type(kind)} htmlk_mul_{kind}({c_type(kind)} a, {c_type(kind)} b) {{",
            f"  return htmlk_from_bits_{kind}((uint{size}_t)a * (uint{size}_t)b);",
            "}",
            f"static inline {c_type(kind)} htmlk_neg_{kind}({c_type(kind)} a) {{",
            f"  return htmlk_from_bits_{kind}((uint{size}_t)0 - (uint{size}_t)a);",
            "}",
        ])
    # C11 signed division overflows for INT_MIN / -1, and all division by zero
    # is undefined. Explicitly trap zeros and define wraparound for that one
    # signed overflow case, without evaluating undefined C expressions.
    for kind in INTEGER_TYPES:
        t = c_type(kind)
        signed = kind in SIGNED_TYPES
        bits = width(kind)
        for operation, symbol in (("div", "/"), ("mod", "%")):
            result.extend([
                f"static inline {t} htmlk_{operation}_{kind}({t} a, {t} b) {{",
                "  if (b == 0) htmlk_divide_by_zero();",
            ])
            if signed:
                overflow_return = (
                    f"INT{bits}_MIN" if operation == "div" else f"({t})0"
                )
                result.extend([
                    f"  if (a == INT{bits}_MIN && b == ({t})-1) return {overflow_return};",
                ])
            result.extend([
                f"  return ({t})(a {symbol} b);",
                "}",
            ])
    for kind in ("u32", "u64"):
        size = width(kind)
        t = c_type(kind)
        result.extend([
            f"static inline {t} htmlk_shl_{kind}({t} a, {t} shift) {{",
            f"  return shift >= {size} ? ({t})0 : ({t})(a << shift);",
            "}",
            f"static inline {t} htmlk_shr_{kind}({t} a, {t} shift) {{",
            f"  return shift >= {size} ? ({t})0 : ({t})(a >> shift);",
            "}",
        ])
    return result


def _language_module():
    """The canonical front-end module, imported only when an analysis runs."""
    if __package__:
        from . import language
    else:
        import language
    return language


def estimate_bounds(nodes, *, call_cost=None, enforce=None):
    """Conservative path bound for output bytes and source-level work."""
    lang = _language_module()
    max_output = lang.MAX_OUTPUT_BYTES
    newline = lang.print_newline
    output = steps = 0
    for node in nodes:
        tag = node.tag
        direct = call_cost(node) if call_cost is not None else 0
        nout, nsteps = 0, 1 + direct
        if tag == "print":
            # Every <print> form appends a trailing LF unless newline="false".
            tail = 1 if newline(node) else 0
            if "length" in node.attrs:
                size = node.attrs["length"]
                nout = (int(size) if size.isascii() and size.isdecimal()
                        and len(size) <= 18 else max_output + 1) + tail
            elif "value" in node.attrs:
                nout = 21 if tail else 20
            else:
                nout = len("".join(node.text).encode("utf-8")) + tail
        elif tag == "if":
            alternate = (node.children[-1] if node.children and
                         node.children[-1].tag == "else" else None)
            positive = node.children[:-1] if alternate else node.children
            aout, asteps = estimate_bounds(positive, call_cost=call_cost, enforce=enforce)
            bout, bsteps = (estimate_bounds(alternate.children, call_cost=call_cost, enforce=enforce)
                            if alternate else (0, 0))
            nout = max(aout, bout)
            nsteps += max(asteps, bsteps)
        elif tag in {"repeat", "while"}:
            nested_out, nested_steps = estimate_bounds(
                node.children, call_cost=call_cost, enforce=enforce)
            if tag == "repeat":
                count = int(node.attrs["times"])
            elif "max" in node.attrs:
                count = int(node.attrs["max"])
            else:
                count = None
            if count is None:
                nout = 0 if nested_out == 0 else max_output + 1 + nested_out
                nsteps = 1 + 1 + direct + nested_steps
            else:
                nout = count * nested_out
                if tag == "while":
                    # The guard, including calls, may execute count times.
                    nsteps = 1 + count * (1 + direct + nested_steps)
                else:
                    nsteps += count * (nested_steps + (1 if node.source_tag == "for" else 0))
        output += nout
        steps += nsteps
        if enforce is not None:
            enforce(node, output, steps)
    return output, steps


def _frame_size(fn, structs, funcs, *, entry=False):
    """Conservative per-call stack estimate shared by the C and N2 backends.

    ``entry`` estimates the Linux <main> frame instead: its top-level numeric
    arrays above the stack length live in static .bss, not on the stack.
    """
    lang = _language_module()
    struct_details = lang.struct_details
    total = 64
    for kind in fn.param_types.values():
        name = struct_details(kind)
        total += (16 if kind == lang.BYTES_REF or lang.array_is_ref(kind) else
                  8 * len(structs[name].fields) if name else 8)
    # N2 reserves one scratch block per struct-returning call site and one
    # destination slot for a struct-returning function's own result; the IR
    # also binds a nested struct call to a hidden local.
    struct_returns = {}
    for name, other in funcs.items():
        sname = struct_details(other.return_type)
        if sname is not None:
            struct_returns[name] = 8 * len(structs[sname].fields)
    if struct_details(fn.return_type) is not None:
        total += 8

    def note_expr(text):
        nonlocal total
        called = re.findall(r"\b([A-Za-z_][A-Za-z_0-9]*)\s*\(", text)
        if not called:
            return
        stripped = text.strip()
        bare = None
        match = re.match(r"([A-Za-z_][A-Za-z_0-9]*)\s*\(", stripped)
        if match is not None and stripped.endswith(")"):
            depth = 0
            for index in range(match.end() - 1, len(stripped)):
                if stripped[index] == "(":
                    depth += 1
                elif stripped[index] == ")":
                    depth -= 1
                    if depth == 0:
                        if index == len(stripped) - 1:
                            bare = match.group(1)
                        break
        for name in called:
            if name in struct_returns:
                total += struct_returns[name] * (1 if name == bare else 2)

    def walk(nodes, top=False):
        nonlocal total
        for node in nodes:
            declared = node.attrs.get("type")
            if (top and node.tag == "array" and declared in lang.INT_TYPES
                    and int(node.attrs.get("length", "1")) > lang.MAX_ARRAY_LENGTH):
                continue  # static storage, not part of the frame
            if node.tag in ("let", "input"):
                if node.tag == "let" and declared == lang.BYTES_TYPE:
                    total += (int(node.attrs["length"]) + 7) // 8 * 8
                else:
                    total += 8 * len(structs[declared].fields) if declared in structs else 8
            elif node.tag == "array":
                slots = len(structs[declared].fields) if declared in structs else 1
                total += 8 * slots * max(1, int(node.attrs.get("length", "1")))
            elif node.tag == "repeat" or (node.tag == "while" and "max" in node.attrs):
                # A <for> also keeps its visible index binding in N2's frame.
                total += 16 if node.source_tag == "for" else 8
            for key in ("value", "test", "index", "expr", "length"):
                text = node.attrs.get(key, "")
                if text:
                    note_expr(text)
            walk(node.children)

    walk(fn.body, top=entry)
    return (total + 15) // 16 * 16


def _linux_callees(nodes, names):
    """Every declared function a statement list calls, iteratively."""
    callees = set()
    pending = list(nodes)
    while pending:
        node = pending.pop()
        for key in ("value", "test", "index", "expr", "length", "name"):
            callees.update(n for n in re.findall(
                r"\b([A-Za-z_][A-Za-z_0-9]*)\s*\(", node.attrs.get(key, ""))
                if n in names)
        pending.extend(node.children)
    return callees


def check_linux_stack(funcs, structs, entry, graph):
    """Static stack check for Linux frames outside the recursion budget.

    Linux lifts the small array/function/call-depth counts, so a deep chain of
    non-recursive calls or a large stack array could otherwise overflow the
    process stack. Every frame on the deepest non-recursive path from <main>
    (each recursive function counts one frame here; its depth has its own
    MAX_STACK_BUDGET) must fit in MAX_LINUX_CHAIN_STACK together. Iterative,
    so a long chain never meets Python's recursion limit.
    """
    lang = _language_module()
    budget = MAX_LINUX_CHAIN_STACK
    cost = {}
    via = {}
    for root in funcs:
        if root in cost:
            continue
        work = [(root, False)]
        while work:
            name, expanded = work.pop()
            if name in cost:
                continue
            callees = [c for c in graph[name] if not funcs[c].recursive or c == name]
            callees = [c for c in callees if c != name]
            if not expanded:
                work.append((name, True))
                work.extend((c, False) for c in callees if c not in cost)
                continue
            best = max(callees, key=lambda c: cost[c], default=None)
            cost[name] = funcs[name].frame_size + (cost[best] if best else 0)
            via[name] = best
    main_frame = _frame_size(SimpleNamespace(param_types={}, return_type="u64",
                                             body=entry), structs, funcs, entry=True)
    top = _linux_callees(entry, set(funcs))
    best = max(top, key=lambda c: cost[c], default=None)
    total = main_frame + (cost[best] if best else 0)
    if total > budget:
        chain = ["main"]
        while best is not None:
            chain.append(best)
            best = via[best]
        node = funcs[chain[1]].source_node if len(chain) > 1 else (entry[0] if entry else None)
        message = (f"the deepest call path {' -> '.join(chain)} needs about "
                   f"{total} bytes of stack, over the {budget}-byte (2 MiB) "
                   f"static frame budget; move large arrays into a top-level "
                   f"<array> in <main> (static storage) or shorten the chain")
        if node is None:  # pragma: no cover - a program always has a statement
            raise lang.CompileError(message)
        lang.fail(node, message)


def apply_linux_recursion(funcs, structs, entry=None):
    """Linux-only bounded recursion: shared 4 MiB stack budget per group."""
    lang = _language_module()
    names = set(funcs)
    graph = {name: _linux_callees(fn.body, names) for name, fn in funcs.items()}
    for name, fn in funcs.items():
        seen = set()
        stack = list(graph[name])
        while stack and not fn.recursive:
            cur = stack.pop()
            if cur == name:
                fn.recursive = True
            elif cur not in seen:
                seen.add(cur)
                stack.extend(graph[cur])
        fn.frame_size = _frame_size(fn, structs, funcs)
    reach = {}
    for name in funcs:
        seen = {name}
        stack = list(graph[name])
        while stack:
            cur = stack.pop()
            if cur not in seen:
                seen.add(cur)
                stack.extend(graph[cur])
        reach[name] = seen
    weights = {}
    remaining = {name for name, fn in funcs.items() if fn.recursive}
    while remaining:
        seed = remaining.pop()
        group = {seed}
        frontier = [seed]
        while frontier:
            cur = frontier.pop()
            for other in list(remaining):
                if other in reach[cur] or cur in reach[other]:
                    remaining.remove(other)
                    group.add(other)
                    frontier.append(other)
        active = set(group)
        for other in funcs:
            if (other not in active and
                    any(other in reach[member] for member in group) and
                    any(member in reach[other] for member in group)):
                active.add(other)
        weight = max(funcs[member].frame_size for member in active)
        for member in group:
            weights[member] = weight
    for name, fn in funcs.items():
        weight = weights.get(name, fn.frame_size)
        max_allowed = lang.MAX_STACK_BUDGET // weight
        if fn.recursive and max_allowed < 1:
            lang.fail(fn.source_node,
                      f"recursive function {name!r} needs a {weight}-byte frame, "
                      f"larger than the whole 4 MiB recursion stack budget "
                      f"({lang.MAX_STACK_BUDGET} bytes); move its large arrays to a "
                      f"top-level <array> in <main>")
        raw = fn.source_node.attrs.get("max_depth")
        if raw is None:
            fn.max_depth = min(lang.MAX_DEFAULT_DEPTH, max_allowed)
            continue
        digits = raw.lstrip("0")
        requested = (int(digits) if len(digits) <= len(str(lang.MAX_STACK_BUDGET))
                     else lang.MAX_STACK_BUDGET + 1)
        if requested > max_allowed:
            lang.fail(fn.source_node,
                      f"max_depth={raw} exceeds the 4 MiB stack budget ({lang.MAX_STACK_BUDGET} "
                      f"bytes): frame size is {weight} bytes, so the maximum max_depth "
                      f"is {max_allowed}")
        fn.max_depth = requested
    if entry is not None:
        check_linux_stack(funcs, structs, entry, graph)


def function_costs(functions, calls_by_function, *, target="kernel"):
    """Validate the call graph and expand calls at their source statements."""
    lang = _language_module()
    fail = lang.fail
    costs = {}

    def visit(name, chain=()):
        if name in chain and target != "linux":
            fail(functions[name].source_node,
                 "recursive function calls: " + " -> ".join((*chain, name)))
        if name not in costs:
            # Recursion and depth checks include zero-trip and unreachable calls.
            callees = {callee for calls in calls_by_function[name].values()
                       for callee in calls}
            children = {}
            for child in sorted(callees):
                if target == "linux" and functions[child].recursive:
                    children[child] = (0, 0)  # runtime max_depth bounds the cycle
                else:
                    children[child] = visit(child, (*chain, name))
            depth = 1 + max((height for _, height in children.values()), default=0)

            def call_cost(node):
                return sum(count * children[callee][0] for callee, count in
                           calls_by_function[name].get(id(node), {}).items())

            _, steps = estimate_bounds(functions[name].body, call_cost=call_cost)
            if target == "kernel" and steps > lang.MAX_RUNTIME_STEPS:
                fail(functions[name].source_node, "function invocation work limit exceeded")
            costs[name] = (steps, depth)
        depth_limit = MAX_LINUX_FUNCTION_DEPTH if target == "linux" else lang.MAX_FUNCTION_DEPTH
        if (target != "linux" or not functions[name].recursive) and \
                len(chain) + costs[name][1] > depth_limit:
            fail(functions[name].source_node,
                 f"function call depth exceeds {depth_limit}")
        return costs[name]

    for name in functions:
        visit(name)
    return {name: steps for name, (steps, _) in costs.items()}


#: Why the browser keeps the bounded Ring3 profile (see check_untimed_user).
UNTIMED_REASON = ("without the x2APIC user timer (the browser /live/ guest or an "
                  "untimed build) only statically bounded Ring3 programs may run")


@deep_recursion
def check_untimed_user(source):
    """Re-apply the bounded Ring3 profile for a guest without a user timer.

    Ring3 programs normally run under the mandatory x2APIC CPU-time limit, so
    the compiler accepts unbounded loops and streaming reports for target
    "user". The browser /live/ guest (v86) has no x2APIC, and an explicit
    ``build_boot.py --user-untimed-bounded`` kernel has no user timer, so they
    must prove termination statically instead: every loop names a cap of at most
    MAX_LOOP_TIMES, the expanded work fits MAX_RUNTIME_STEPS, the output fits
    MAX_OUTPUT_BYTES and at most eight reports can be emitted. Raises the same
    located CompileError messages the bounded profile always used.

    Runs under ``deep_recursion`` like every other compiler entry point: this
    function calls ``lang.parse`` and ``ir.lower_program`` directly, and the
    latter is not decorated itself, so a long <elseif>/<switch> chain used to
    escape as a raw RecursionError instead of one located CompileError.
    """
    lang = _language_module()
    if __package__:
        from . import ir
    else:
        import ir
    program = lang.parse(source, target="user")
    cap = lang.MAX_LOOP_TIMES

    def walk(nodes):
        for node in nodes:
            tag = node.tag
            if tag == "repeat":
                count = int(node.attrs["times"])
                if count > cap and node.source_tag == "for":
                    first = int(node.attrs["from"])
                    lang.fail(node, "for requires ascending inclusive u64 bounds and at "
                                    f"most {cap} iterations (from={first} to="
                                    f"{first + count - 1} spans {count}, {count - cap} "
                                    f"over the limit); {UNTIMED_REASON}")
                if count > cap:
                    lang.fail(node, f"repeat times must be between 0 and {cap} "
                                    f"(got {count}); {UNTIMED_REASON}")
            elif tag == "while":
                if "max" not in node.attrs:
                    lang.fail(node, "invalid attributes on <while>; unknown=[], "
                                    f"missing=['max'] ({UNTIMED_REASON})")
                if int(node.attrs["max"]) > cap:
                    lang.fail(node, f"while max must be between 0 and {cap} "
                                    f"(got {node.attrs['max']}); {UNTIMED_REASON}")
            walk(node.children)

    walk(program.statements)
    for definition in program.functions.values():
        walk(definition.body)
    lang.report_budget(program.statements)
    budget = ir.lower_program(program, target="user", source=source).budget
    if budget.estimated_output_bytes > lang.MAX_OUTPUT_BYTES:
        raise lang.CompileError(
            f"estimated output exceeds {lang.MAX_OUTPUT_BYTES} bytes (worst case "
            f"{budget.estimated_output_bytes}); {UNTIMED_REASON}")
    if budget.estimated_steps > lang.MAX_RUNTIME_STEPS:
        raise lang.CompileError(
            f"estimated work exceeds {lang.MAX_RUNTIME_STEPS} steps (worst case "
            f"{budget.estimated_steps}); {UNTIMED_REASON}")
