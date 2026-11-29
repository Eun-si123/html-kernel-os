"""Compile scoped, typed u32/u64 function statements to native C.

One checked AST drives both kernel and Linux targets. Functions cannot use
global state or I/O; every variable binding resolves to a unique C local.
"""
from __future__ import annotations

from collections import Counter

if __package__:
    from .language import (
        FunctionDef, MAX_FUNCTION_DEPTH, MAX_RUNTIME_STEPS,
        expression, fail, validate_name, array_code, array_details, estimate_bounds,
    )
    from .numeric_types import c_type
else:
    from language import (
        FunctionDef, MAX_FUNCTION_DEPTH, MAX_RUNTIME_STEPS,
        expression, fail, validate_name, array_code, array_details, estimate_bounds,
    )
    from numeric_types import c_type


def compile_functions(functions: dict[str, FunctionDef]) -> tuple[list[str], dict[str, int]]:
    lines: list[str] = []
    calls_by_function: dict[str, dict[int, Counter[str]]] = {}
    edges: dict[str, set[str]] = {}

    for fn in functions.values():
        params = ", ".join(
            f"{c_type(fn.param_types.get(arg, 'u64'))} htmlk_v_{arg}"
            for arg in fn.params
        ) or "void"
        result_type = c_type(fn.return_type)
        lines.append(f"{result_type} htmlk_fn_{fn.name}({params});")

    for fn in functions.values():
        params = ", ".join(
            f"{c_type(fn.param_types.get(arg, 'u64'))} htmlk_v_{arg}"
            for arg in fn.params
        ) or "void"
        result_type = c_type(fn.return_type)
        code = [f"{result_type} htmlk_fn_{fn.name}({params}) {{"]
        # Unused parameters are legal, even when GCC uses -Wextra -Werror.
        for param in fn.params:
            code.append(f"  (void)htmlk_v_{param};")
        scopes: list[dict[str, str]] = [
            {arg: f"htmlk_v_{arg}" for arg in fn.params}
        ]
        type_scopes: list[dict[str, str]] = [
            {arg: fn.param_types.get(arg, "u64") for arg in fn.params}
        ]
        calls_by_node: dict[int, Counter[str]] = {}
        referenced: set[str] = set()
        bindings = 0
        loops = 0
        body_steps = 0

        def resolve() -> dict[str, str]:
            merged = {}
            for scope in scopes:
                merged.update(scope)
            return merged

        def resolve_types() -> dict[str, str]:
            merged = {}
            for scope in type_scopes:
                merged.update(scope)
            return merged

        def emit(nodes: list, indent: int, weight: int) -> None:
            nonlocal bindings, loops, body_steps
            pad = "  " * indent
            for node in nodes:
                body_steps += weight
                if body_steps > MAX_RUNTIME_STEPS:
                    fail(node, "function statement work budget exceeded")

                def checked(expr: str, *, boolean: bool = False,
                            expected_type: str | None = None,
                            type_out: list[str] | None = None) -> str:
                    called: list[str] = []
                    value = expression(expr, node, resolve(), boolean=boolean,
                                       functions=functions, calls=called,
                                       variable_types=resolve_types(),
                                       expected_type=expected_type, type_out=type_out)
                    calls_by_node.setdefault(id(node), Counter()).update(called)
                    referenced.update(called)
                    return value

                if node.tag == "let":
                    name = validate_name(node)
                    if name in scopes[-1]:
                        fail(node, f"variable {name!r} already declared in this scope")
                    detected: list[str] = []
                    value = checked(node.attrs["value"], expected_type=node.attrs.get("type"),
                                    type_out=detected)  # before binding
                    typ = detected[0]
                    symbol = f"htmlk_local_{fn.name}_{bindings}"
                    bindings += 1
                    scopes[-1][name] = symbol
                    type_scopes[-1][name] = typ
                    ctype = c_type(typ)
                    code.extend((f"{pad}{ctype} {symbol} = {value};",
                                 f"{pad}(void){symbol};"))
                elif node.tag == "array":
                    name = validate_name(node)
                    if name in scopes[-1]:
                        fail(node, f"variable {name!r} already declared in this scope")
                    typ = node.attrs["type"]
                    size = int(node.attrs["length"])
                    symbol = f"htmlk_local_{fn.name}_{bindings}"
                    bindings += 1
                    scopes[-1][name] = symbol
                    type_scopes[-1][name] = array_code(typ, size)
                    code.extend((f"{pad}{c_type(typ)} {symbol}[{size}] = {{0}};",
                                 f"{pad}(void){symbol};"))
                elif node.tag == "store":
                    name = validate_name(node)
                    detail = array_details(resolve_types().get(name, ""))
                    if detail is None:
                        fail(node, f"undefined array {name!r}; declare <array> first")
                    element, _ = detail
                    location = checked(f"{name}[{node.attrs['index']}]", expected_type=element)
                    value = checked(node.attrs["value"], expected_type=element)
                    code.append(f"{pad}{location} = {value};")
                elif node.tag == "set":
                    name = validate_name(node)
                    variables = resolve()
                    if name not in variables:
                        fail(node, f"undefined variable {name!r}")
                    if array_details(resolve_types()[name]) is not None:
                        fail(node, f"array {name!r} requires an indexed element; use <store>")
                    code.append(f"{pad}{variables[name]} = "
                                f"{checked(node.attrs['value'], expected_type=resolve_types()[name])};")
                elif node.tag == "if":
                    condition = checked(node.attrs["test"], boolean=True)
                    alternate = (node.children[-1] if node.children and
                                 node.children[-1].tag == "else" else None)
                    true_body = node.children[:-1] if alternate else node.children
                    code.append(f"{pad}if ({condition}) {{")
                    scopes.append({})
                    type_scopes.append({})
                    before_branch = body_steps
                    emit(true_body, indent + 1, weight)
                    true_end = body_steps
                    scopes.pop()
                    type_scopes.pop()
                    if alternate is not None:
                        body_steps = before_branch
                        code.append(f"{pad}}} else {{")
                        scopes.append({})
                        type_scopes.append({})
                        emit(alternate.children, indent + 1, weight)
                        scopes.pop()
                        type_scopes.pop()
                        body_steps = max(true_end, body_steps)
                    code.append(f"{pad}}}")
                elif node.tag == "repeat":
                    count = int(node.attrs["times"])
                    loop = f"htmlk_repeat_{fn.name}_{loops}"
                    loops += 1
                    code.append(f"{pad}for (uint64_t {loop} = 0;"
                                f" {loop} < UINT64_C({count}); ++{loop}) {{")
                    scopes.append({})
                    type_scopes.append({})
                    if node.source_tag == "for":
                        body_steps += weight * count
                        if body_steps > MAX_RUNTIME_STEPS:
                            fail(node, "function statement work budget exceeded")
                        name = node.attrs["name"]
                        symbol = f"htmlk_local_{fn.name}_{bindings}"
                        bindings += 1
                        scopes[-1][name] = symbol
                        type_scopes[-1][name] = "u64"
                        code.extend((f"{pad}  uint64_t {symbol} = UINT64_C({node.attrs['from']}) + {loop};",
                                     f"{pad}  (void){symbol};"))
                    emit(node.children, indent + 1, weight * count)
                    scopes.pop()
                    type_scopes.pop()
                    code.append(f"{pad}}}")
                elif node.tag == "while":
                    count = int(node.attrs["max"])
                    condition = checked(node.attrs["test"], boolean=True)
                    body_steps += weight * count  # guard evaluations
                    if body_steps > MAX_RUNTIME_STEPS:
                        fail(node, "function statement work budget exceeded")
                    loop = f"htmlk_repeat_{fn.name}_{loops}"
                    loops += 1
                    code.append(f"{pad}for (uint64_t {loop} = 0;"
                                f" {loop} < UINT64_C({count}) && ({condition}); ++{loop}) {{")
                    scopes.append({})
                    type_scopes.append({})
                    emit(node.children, indent + 1, weight * count)
                    scopes.pop()
                    type_scopes.pop()
                    code.append(f"{pad}}}")
                elif node.tag == "return":
                    code.append(f"{pad}return "
                                f"{checked(node.attrs['value'], expected_type=fn.return_type)};")
                elif node.tag == "break":
                    code.append(f"{pad}break;")
                elif node.tag == "continue":
                    code.append(f"{pad}continue;")
                else:
                    fail(node, f"unsupported statement <{node.tag}> inside function")
        emit(fn.body, 1, 1)
        code.append("}")
        lines.extend(code)
        calls_by_function[fn.name] = calls_by_node
        # Include even unreachable/zero-trip references for cycle/depth checks.
        edges[fn.name] = referenced

    costs: dict[str, tuple[int, int]] = {}

    def visit(name: str, chain: tuple[str, ...] = ()) -> tuple[int, int]:
        if name in chain:
            fail(functions[name].source_node,
                 "recursive function calls: " + " -> ".join((*chain, name)))
        if name not in costs:
            children = {child: visit(child, (*chain, name)) for child in sorted(edges[name])}
            depth = 1 + max((height for _, height in children.values()), default=0)
            def call_cost(node):
                return sum(count * children[callee][0] for callee, count in
                           calls_by_function[name].get(id(node), {}).items())
            _, steps = estimate_bounds(functions[name].body, call_cost=call_cost)
            if steps > MAX_RUNTIME_STEPS:
                fail(functions[name].source_node, "function invocation work limit exceeded")
            costs[name] = (steps, depth)
        if len(chain) + costs[name][1] > MAX_FUNCTION_DEPTH:
            fail(functions[name].source_node,
                 f"function call depth exceeds {MAX_FUNCTION_DEPTH}")
        return costs[name]

    for name in functions:
        visit(name)
    return lines, {name: steps for name, (steps, _) in costs.items()}
