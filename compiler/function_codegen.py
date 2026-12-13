"""Compile scoped, typed u32/u64 function statements to native C.

One checked AST drives both kernel and Linux targets. Functions cannot use
global state or I/O; every variable binding resolves to a unique C local.
"""
from __future__ import annotations

from collections import Counter

if __package__:
    from .language import (
        FunctionDef, INT_TYPES, MAX_FUNCTION_DEPTH, MAX_RUNTIME_STEPS, StructDef,
        expression, fail, validate_name, array_code, array_details, array_element,
        c_declaration, element_code, estimate_bounds, struct_code, struct_details, struct_member,
        struct_store, set_target,
    )
    from .numeric_types import c_type
else:
    from language import (
        FunctionDef, INT_TYPES, MAX_FUNCTION_DEPTH, MAX_RUNTIME_STEPS, StructDef,
        expression, fail, validate_name, array_code, array_details, array_element,
        c_declaration, element_code, estimate_bounds, struct_code, struct_details, struct_member,
        struct_store, set_target,
    )
    from numeric_types import c_type


def compile_functions(functions: dict[str, FunctionDef],
                      structs: dict[str, StructDef] | None = None
                      ) -> tuple[list[str], dict[str, int]]:
    structs = structs or {}
    lines: list[str] = []
    calls_by_function: dict[str, dict[int, Counter[str]]] = {}
    edges: dict[str, set[str]] = {}

    for fn in functions.values():
        params = ", ".join(
            c_declaration(fn.param_types.get(arg, "u64"), f"htmlk_v_{arg}")
            for arg in fn.params
        ) or "void"
        result_type = c_type(fn.return_type)
        lines.append(f"{result_type} htmlk_fn_{fn.name}({params});")

    for fn in functions.values():
        params = ", ".join(
            c_declaration(fn.param_types.get(arg, "u64"), f"htmlk_v_{arg}")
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
                                       expected_type=expected_type, type_out=type_out,
                                       structs=structs)
                    calls_by_node.setdefault(id(node), Counter()).update(called)
                    referenced.update(called)
                    return value

                def checked_index(source: str, length: int) -> str:
                    """One array index under the same rule a scalar load uses."""
                    called: list[str] = []
                    text = expression(source, node, resolve(), functions=functions,
                                      calls=called, variable_types=resolve_types(),
                                      structs=structs, index_only=length)
                    calls_by_node.setdefault(id(node), Counter()).update(called)
                    referenced.update(called)
                    return text

                if node.tag == "let":
                    name = validate_name(node)
                    if name in scopes[-1]:
                        fail(node, f"variable {name!r} already declared in this scope")
                    declared = node.attrs.get("type")
                    if declared is not None and declared not in INT_TYPES:
                        definition = structs.get(declared)
                        if definition is None:
                            fail(node, f"unknown struct type {declared!r}; "
                                       f'declare <struct name="{declared}"> first')
                        symbol = f"htmlk_local_{fn.name}_{bindings}"
                        bindings += 1
                        scopes[-1][name] = symbol
                        type_scopes[-1][name] = struct_code(declared)
                        code.append(f"{pad}struct htmlk_struct_{declared} {symbol};")
                        for field, _typ in definition.fields:
                            code.append(f"{pad}{symbol}.{struct_member(field)} = 0;")
                        code.append(f"{pad}(void){symbol};")
                    else:
                        detected: list[str] = []
                        value = checked(node.attrs["value"], expected_type=declared,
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
                    element = element_code(typ)
                    size = int(node.attrs["length"])
                    symbol = f"htmlk_local_{fn.name}_{bindings}"
                    bindings += 1
                    scopes[-1][name] = symbol
                    type_scopes[-1][name] = array_code(element, size)
                    if struct_details(element) is not None:
                        fields = structs[typ].fields
                        zero = f"htmlk_array_init_{fn.name}_{bindings}"
                        code.append(f"{pad}struct htmlk_struct_{typ} {symbol}[{size}];")
                        # The loop variable is scoped to its for statement and
                        # used by the condition, so it needs no (void) line.
                        code.append(f"{pad}for (uint64_t {zero} = 0; "
                                    f"{zero} < UINT64_C({size}); ++{zero}) {{")
                        for field, _field_type in fields:
                            code.append(f"{pad}  {symbol}[{zero}].{struct_member(field)} = 0;")
                        code.append(f"{pad}}}")
                        code.append(f"{pad}(void){symbol};")
                    else:
                        code.extend((f"{pad}{c_type(typ)} {symbol}[{size}] = {{0}};",
                                     f"{pad}(void){symbol};"))
                elif node.tag == "store":
                    name = validate_name(node)
                    detail = array_details(resolve_types().get(name, ""))
                    if detail is None:
                        fail(node, f"undefined array {name!r}; declare <array> first")
                    element, _ = detail
                    if struct_details(element) is not None:
                        fail(node, f"array {name!r} holds struct "
                                   f"{struct_details(element)} elements; write one "
                                   f"field with <set name=\"{name}[index].field\">")
                    location = checked(f"{name}[{node.attrs['index']}]", expected_type=element)
                    value = checked(node.attrs["value"], expected_type=element)
                    code.append(f"{pad}{location} = {value};")
                elif node.tag == "set":
                    base, index, field = set_target(node)
                    variables = resolve()
                    if base not in variables:
                        fail(node, f"undefined variable {base!r}")
                    if index is not None:
                        detail = array_details(resolve_types()[base])
                        if detail is None:
                            fail(node, f"variable {base!r} is not an array; only an "
                                       f"array element takes an index")
                        element, length = detail
                        struct_name = struct_details(element)
                        if struct_name is None:
                            fail(node, f"array {base!r} holds {element} elements and "
                                       f"no struct fields; store a value with <store>")
                        if field is None:
                            fail(node, f"array {base!r} holds struct {struct_name} "
                                       f"elements; write one field with "
                                       f'<set name="{base}[index].field">')
                        fields = structs[struct_name].field_types
                        if field not in fields:
                            fail(node, f"struct {struct_name} has no field {field!r}")
                        field_type = fields[field]
                        index_c = checked_index(index, length)
                        value = checked(node.attrs["value"], expected_type=field_type)
                        location = array_element(variables[base], index_c, length)
                        code.append(f"{pad}{location}.{struct_member(field)} = "
                                    f"{struct_store(field_type, value)};")
                    elif field is None:
                        if array_details(resolve_types()[base]) is not None:
                            if struct_details(array_details(resolve_types()[base])[0]) is not None:
                                fail(node, f"array {base!r} holds struct "
                                           f"{struct_details(array_details(resolve_types()[base])[0])} "
                                           f"elements; write one field with "
                                           f'<set name="{base}[index].field">')
                            fail(node, f"array {base!r} requires an indexed element; use <store>")
                        struct_name = struct_details(resolve_types()[base])
                        if struct_name is not None:
                            fail(node, f"struct value {base!r} requires a field; "
                                       f'use <set name="{base}.field">')
                        code.append(f"{pad}{variables[base]} = "
                                    f"{checked(node.attrs['value'], expected_type=resolve_types()[base])};")
                    else:
                        struct_name = struct_details(resolve_types()[base])
                        if struct_name is None:
                            fail(node, f"variable {base!r} is not a struct; field access "
                                       f'needs <let name="{base}" type="StructName"/>')
                        fields = structs[struct_name].field_types
                        if field not in fields:
                            fail(node, f"struct {struct_name} has no field {field!r}")
                        field_type = fields[field]
                        value = checked(node.attrs["value"], expected_type=field_type)
                        code.append(f"{pad}{variables[base]}.{struct_member(field)} = "
                                    f"{struct_store(field_type, value)};")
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
