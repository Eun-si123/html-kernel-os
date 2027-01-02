"""Compile scoped, typed u32/u64 function statements to native C.

One checked AST drives both kernel and Linux targets. Functions cannot use
global state or I/O; every variable binding resolves to a unique C local.
"""
from __future__ import annotations

from collections import Counter

if __package__:
    from .language import (
        BYTES_REF, BYTES_TYPE, DYNAMIC_LENGTH, FunctionDef, INPUT_KIND, MAX_RUNTIME_STEPS,
        READ_LINUX_ONLY, READ_MODES, SCALAR_TYPES, StructDef,
        expression, fail, validate_name, array_code, array_details, array_element, array_is_ref,
        bytes_code, bytes_is_ref, bytes_length, bytes_print_value_error, bytes_set_error,
        bytes_text_literal, c_declaration, check_bytes_count_target, check_input_ok,
        check_read_targets, element_code,
        function_costs, halt_code_literal, is_bytes_kind, print_newline, print_stream,
        scatter_name, struct_code, struct_details, struct_member, struct_store,
        struct_target_type, set_target,
    )
    from .numeric_types import NOT_AN_ARRAY_STORE, c_type
else:
    from language import (
        BYTES_REF, BYTES_TYPE, DYNAMIC_LENGTH, FunctionDef, INPUT_KIND, MAX_RUNTIME_STEPS,
        READ_LINUX_ONLY, READ_MODES, SCALAR_TYPES, StructDef,
        expression, fail, validate_name, array_code, array_details, array_element, array_is_ref,
        bytes_code, bytes_is_ref, bytes_length, bytes_print_value_error, bytes_set_error,
        bytes_text_literal, c_declaration, check_bytes_count_target, check_input_ok,
        check_read_targets, element_code,
        function_costs, halt_code_literal, is_bytes_kind, print_newline, print_stream,
        scatter_name, struct_code, struct_details, struct_member, struct_store,
        struct_target_type, set_target,
    )
    from numeric_types import NOT_AN_ARRAY_STORE, c_type


def _result_type(kind: str) -> str:
    """The generated C return type of one function.

    A scalar keeps its fixed-width type; a declared struct uses the one
    canonical aggregate type every backend lays out slot by slot.
    """
    if kind == "void":
        return "void"
    struct_name = struct_details(kind)
    if struct_name is not None:
        return f"struct htmlk_struct_{struct_name}"
    return c_type(kind)


def compile_functions(functions: dict[str, FunctionDef],
                      structs: dict[str, StructDef] | None = None,
                      *, target: str = "kernel"
                      ) -> tuple[list[str], dict[str, int]]:
    structs = structs or {}
    # Linux and timed Ring3 lift the 20,000-step work budget and the
    # 64-iteration loop cap; only ring0 Kernel functions keep both.
    linux = target == "linux"
    kernel = target == "kernel"
    lines: list[str] = []
    calls_by_function: dict[str, dict[int, Counter[str]]] = {}

    for fn in functions.values():
        params = ", ".join(
            c_declaration(fn.param_types.get(arg, "u64"), f"htmlk_v_{arg}")
            for arg in fn.params
        ) or "void"
        # A struct-returning function declares and defines the canonical
        # ``struct htmlk_struct_Name`` result type, so the generated C copies
        # the returned slots by value exactly as it copies a struct argument.
        result_type = _result_type(fn.return_type)
        lines.append(f"{result_type} htmlk_fn_{fn.name}({params});")

    for fn in functions.values():
        params = ", ".join(
            c_declaration(fn.param_types.get(arg, "u64"), f"htmlk_v_{arg}")
            for arg in fn.params
        ) or "void"
        result_type = _result_type(fn.return_type)
        recursive = linux and fn.recursive and fn.max_depth > 0
        # The recursive implementation uses its own prefix, disjoint from the
        # public htmlk_fn_* namespace, so a user function named {name}_impl
        # cannot collide with it.
        symbol = f"htmlk_impl_fn_{fn.name}" if recursive else f"htmlk_fn_{fn.name}"
        code = [f"{'static ' if recursive else ''}{result_type} {symbol}({params}) {{"]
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
                if kernel and body_steps > MAX_RUNTIME_STEPS:
                    fail(node, "function statement work budget exceeded")

                def checked(expr: str, *, boolean: bool = False,
                            expected_type: str | None = None,
                            struct_expected: str | None = None,
                            type_out: list[str] | None = None,
                            byte_store: bool = False,
                            halt_code: bool = False,
                            statement_call: bool = False,
                            called_out: list[str] | None = None,
                            effect_out: list[bool] | None = None) -> str:
                    called: list[str] = []
                    value = expression(expr, node, resolve(), boolean=boolean,
                                       functions=functions, calls=called,
                                       variable_types=resolve_types(),
                                       expected_type=expected_type, type_out=type_out,
                                       structs=structs, struct_expected=struct_expected,
                                       byte_store=byte_store, halt_code=halt_code,
                                       sequence=linux,
                                       statement_call=statement_call, effect_out=effect_out)
                    if called_out is not None:
                        called_out.extend(called)
                    calls_by_node.setdefault(id(node), Counter()).update(called)
                    return value

                def checked_index(source: str, length: int, label: str = "array",
                                  called_out: list[str] | None = None,
                                  effect_out: list[bool] | None = None) -> str:
                    """One array or bytes index under the same rule a load uses."""
                    called: list[str] = []
                    text = expression(source, node, resolve(), functions=functions,
                                      calls=called, variable_types=resolve_types(),
                                      structs=structs, index_only=length, index_label=label,
                                      sequence=linux, effect_out=effect_out)
                    if called_out is not None:
                        called_out.extend(called)
                    calls_by_node.setdefault(id(node), Counter()).update(called)
                    return text

                def checked_count(source: str, capacity: int,
                                  called_out: list[str] | None = None,
                                  effect_out: list[bool] | None = None) -> str:
                    """One raw-bytes print length under the buffer's capacity rule."""
                    called: list[str] = []
                    text = expression(source, node, resolve(), functions=functions,
                                      calls=called, variable_types=resolve_types(),
                                      structs=structs, count_only=capacity, sequence=linux,
                                      effect_out=effect_out)
                    if called_out is not None:
                        called_out.extend(called)
                    calls_by_node.setdefault(id(node), Counter()).update(called)
                    return text

                def checked_slice(offset_source: str, count_source: str,
                                  capacity: int) -> tuple[str, str]:
                    """One raw-bytes print slice under the buffer's capacity rule."""
                    called: list[str] = []
                    count = expression(count_source, node, resolve(), functions=functions,
                                       calls=called, variable_types=resolve_types(),
                                       structs=structs, count_only=capacity,
                                       slice_offset=offset_source, sequence=linux)
                    offset = expression(offset_source, node, resolve(), functions=functions,
                                        calls=called, variable_types=resolve_types(),
                                        structs=structs, offset_only=capacity, sequence=linux)
                    calls_by_node.setdefault(id(node), Counter()).update(called)
                    return offset, count

                if node.tag == "print":
                    if "length" not in node.attrs:  # pragma: no cover - parser gate
                        fail(node, "<print> text and numeric output is not allowed "
                                   "inside a <function>")
                    newline = print_newline(node)
                    base = node.attrs.get("value", "").strip()
                    types = resolve_types()
                    kind = types.get(base, "") if base else ""
                    if not is_bytes_kind(kind):
                        fail(node, bytes_print_value_error(node.attrs.get("value", "")))
                    ref = bytes_is_ref(kind)
                    capacity = DYNAMIC_LENGTH if ref else bytes_length(kind)
                    symbol = resolve()[base]
                    data = f"{symbol}.data" if ref else symbol
                    limit = f"{symbol}.len" if ref else f"UINT64_C({capacity})"
                    if "offset" in node.attrs:
                        offset, count = checked_slice(node.attrs["offset"],
                                                      node.attrs["length"], capacity)
                        setup = [
                            f"{pad}  uint64_t htmlk_offset = (uint64_t)({offset});",
                            f"{pad}  uint64_t htmlk_bytes = htmlk_checked_slice(htmlk_offset, "
                            f"(uint64_t)({count}), {limit});",
                        ]
                        byte = f"{data}[htmlk_offset + htmlk_byte]"
                    else:
                        count = checked_count(node.attrs["length"], capacity)
                        setup = [
                            f"{pad}  uint64_t htmlk_bytes = htmlk_checked_count((uint64_t)({count}), "
                            f"{limit});",
                        ]
                        byte = f"{data}[htmlk_byte]"
                    if print_stream(node) == "stderr":
                        tail = f"\n{pad}  (void)fputc(10, stderr);" if newline else ""
                        code.extend([
                            f"{pad}{{",
                            *setup,
                            f"{pad}  (void)fflush(stdout);",
                            f"{pad}  for (uint64_t htmlk_byte = 0; htmlk_byte < htmlk_bytes; "
                            f"++htmlk_byte) (void)fputc((int){byte}, stderr);" + tail,
                            f"{pad}}}",
                        ])
                    else:
                        tail = f"\n{pad}  outb(10);" if newline else ""
                        code.extend([
                            f"{pad}{{",
                            *setup,
                            f"{pad}  for (uint64_t htmlk_byte = 0; htmlk_byte < htmlk_bytes; "
                            f"++htmlk_byte) outb({byte});" + tail,
                            f"{pad}}}",
                        ])
                elif node.tag == "let":
                    name = validate_name(node)
                    if name in scopes[-1]:
                        fail(node, f"variable {name!r} is already declared in this scope")
                    declared = node.attrs.get("type")
                    if declared == BYTES_TYPE:
                        size = int(node.attrs["length"])
                        count_name = (check_bytes_count_target(node, resolve_types(), name)
                                      if "count" in node.attrs else None)
                        symbol = f"htmlk_local_{fn.name}_{bindings}"
                        bindings += 1
                        scopes[-1][name] = symbol
                        type_scopes[-1][name] = bytes_code(size)
                        initial = (bytes_text_literal(node)
                                   if "text" in node.attrs else b"")
                        values = ", ".join(str(b) for b in initial) if initial else "0"
                        code.extend((f"{pad}uint8_t {symbol}[{size}] = {{{values}}};",
                                     f"{pad}(void){symbol};"))
                        if count_name is not None:
                            # count="n": the encoded UTF-8 byte length of the literal.
                            code.append(f"{pad}{resolve()[count_name]} = "
                                        f"UINT64_C({len(initial)});")
                        continue
                    if declared is not None and declared not in SCALAR_TYPES:
                        definition = structs.get(declared)
                        if definition is None:
                            fail(node, f"unknown struct type {declared!r}; "
                                       f'declare <struct name="{declared}"> first')
                        symbol = f"htmlk_local_{fn.name}_{bindings}"
                        bindings += 1
                        scopes[-1][name] = symbol
                        type_scopes[-1][name] = struct_code(declared)
                        if "value" in node.attrs:
                            # One aggregate copy at the declaration, the same
                            # copy C performs for a struct initialiser.
                            value = checked(node.attrs["value"],
                                            struct_expected=struct_code(declared))
                            code.append(f"{pad}struct htmlk_struct_{declared} "
                                        f"{symbol} = {value};")
                            code.append(f"{pad}(void){symbol};")
                            continue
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
                elif node.tag == "read":
                    if not linux:  # pragma: no cover - parser gate
                        fail(node, READ_LINUX_ONLY)
                    capacity, count_name, eof_name, want_name, truncated_name = \
                        check_read_targets(node, resolve_types())
                    variables = resolve()
                    into = variables[node.attrs["into"]]
                    if bytes_is_ref(resolve_types()[node.attrs["into"]]):
                        data, limit = f"{into}.data", f"{into}.len"
                    else:
                        data, limit = into, f"UINT64_C({capacity})"
                    if "arg" in node.attrs:  # pragma: no cover - eof absent by parser gate
                        assert eof_name is None
                        code.append(f"{pad}{variables[count_name]} = htmlk_read_arg("
                                    f"UINT64_C({node.attrs['arg']}), {data}, {limit});")
                    else:
                        mode = node.attrs["mode"]
                        if mode not in READ_MODES:  # pragma: no cover - parser gate
                            fail(node, f'<read> mode must be "line", "word" or "bytes" '
                                       f'(got {mode!r})')
                        done_arg = (f"&{variables[eof_name]}"
                                    if eof_name is not None else "NULL")
                        if mode == "bytes":
                            want_arg = (variables[want_name]
                                        if want_name is not None else limit)
                            code.append(f"{pad}{variables[count_name]} = "
                                        f"htmlk_read_bytes({data}, {limit}, "
                                        f"{want_arg}, {done_arg});")
                        elif mode == "line" and truncated_name is not None:
                            code.append(f"{pad}{variables[count_name]} = "
                                        f"htmlk_read_line_trunc({data}, {limit}, "
                                        f"{done_arg}, &{variables[truncated_name]});")
                        else:
                            helper = ("htmlk_read_line" if mode == "line"
                                      else "htmlk_read_word")
                            code.append(f"{pad}{variables[count_name]} = {helper}("
                                        f"{data}, {limit}, {done_arg});")
                elif node.tag == "input":
                    name = validate_name(node)
                    if name in scopes[-1]:
                        fail(node, f"variable {name!r} is already declared in this scope")
                    ok_name = check_input_ok(node, resolve_types())
                    ok_symbol = resolve()[ok_name] if ok_name is not None else None
                    typ = node.attrs["type"]
                    kind = INPUT_KIND[typ]
                    symbol = f"htmlk_local_{fn.name}_{bindings}"
                    bindings += 1
                    scopes[-1][name] = symbol
                    type_scopes[-1][name] = typ
                    ok_arg = f", &{ok_symbol}" if ok_symbol is not None else ", NULL"
                    if "arg" in node.attrs:
                        call = (f"htmlk_input_number_arg(UINT64_C({node.attrs['arg']}), "
                                f"{kind}u{ok_arg})")
                    else:
                        call = f"htmlk_input_number_stdin({kind}u{ok_arg})"
                    code.extend((f"{pad}{c_type(typ)} {symbol} = ({c_type(typ)})({call});",
                                 f"{pad}(void){symbol};"))
                elif node.tag == "array":
                    name = validate_name(node)
                    if name in scopes[-1]:
                        fail(node, f"variable {name!r} is already declared in this scope")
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
                    raw_type = resolve_types().get(name, "")
                    if is_bytes_kind(raw_type):
                        ref = bytes_is_ref(raw_type)
                        capacity = DYNAMIC_LENGTH if ref else bytes_length(raw_type)
                        ci: list[str] = []
                        cv: list[str] = []
                        ie: list[bool] = []
                        ve: list[bool] = []
                        index_c = checked_index(node.attrs["index"], capacity, "bytes",
                                                called_out=ci, effect_out=ie)
                        value = checked(node.attrs["value"], expected_type="u64",
                                        byte_store=True, called_out=cv, effect_out=ve)
                        symbol = resolve()[name]
                        data = f"{symbol}.data" if ref else symbol
                        limit = f"{symbol}.len" if ref else f"UINT64_C({capacity})"
                        if linux and ie[0] and ve[0]:
                            code.extend([
                                f"{pad}{{",
                                f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                                f"(uint64_t)({index_c}), {limit});",
                                f"{pad}  uint64_t htmlk_seq_1 = {value};",
                                f"{pad}  {data}[htmlk_seq_0] = (unsigned char)(htmlk_seq_1);",
                                f"{pad}}}"])
                        else:
                            code.append(f"{pad}{data}[htmlk_checked_index((uint64_t)("
                                        f"{index_c}), {limit})] = "
                                        f"(unsigned char)({value});")
                        continue
                    detail = array_details(raw_type)
                    if detail is None:
                        if not raw_type:
                            fail(node, f"undefined array {name!r}; declare <array> first")
                        fail(node, NOT_AN_ARRAY_STORE.format(name=name))
                    element, length = detail
                    if struct_details(element) is not None:
                        fail(node, f"array {name!r} holds struct "
                                   f"{struct_details(element)} elements; write one "
                                   f"field with <set name=\"{name}[index].field\">")
                    ci = []
                    cv = []
                    ie = []
                    ve = []
                    index_c = checked_index(node.attrs["index"], length, "array", called_out=ci,
                                            effect_out=ie)
                    value = checked(node.attrs["value"], expected_type=element,
                                    called_out=cv, effect_out=ve)
                    symbol = resolve()[name]
                    def location_of(index_text: str) -> str:
                        if length == DYNAMIC_LENGTH:
                            return (f"{symbol}.data[htmlk_checked_index((uint64_t)("
                                    f"{index_text}), {symbol}.len)]")
                        return array_element(symbol, index_text, length)
                    location = location_of(index_c)
                    if linux and ie[0] and ve[0]:
                        checked_init = (f"htmlk_checked_index((uint64_t)({index_c}), {symbol}.len)"
                                        if length == DYNAMIC_LENGTH else
                                        f"htmlk_checked_index((uint64_t)({index_c}), UINT64_C({length}))")
                        target = (f"{symbol}.data[htmlk_seq_0]" if length == DYNAMIC_LENGTH
                                  else f"{symbol}[htmlk_seq_0]")
                        code.extend([
                            f"{pad}{{",
                            f"{pad}  uint64_t htmlk_seq_0 = {checked_init};",
                            f"{pad}  {c_type(element)} htmlk_seq_1 = {value};",
                            f"{pad}  {target} = htmlk_seq_1;",
                            f"{pad}}}"])
                    else:
                        code.append(f"{pad}{location} = {value};")
                elif node.tag == "set":
                    base, index, field = set_target(node)
                    variables = resolve()
                    if base not in variables:
                        fail(node, f"undefined variable {base!r}")
                    if is_bytes_kind(resolve_types().get(base, "")):
                        fail(node, bytes_set_error(base))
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
                        ci: list[str] = []
                        cv: list[str] = []
                        ie: list[bool] = []
                        index_c = checked_index(index, length, called_out=ci, effect_out=ie)
                        location = array_element(variables[base], index_c, length)
                        if field is None:
                            # One whole struct element: a checked copy of a value
                            # of the same declared struct type.
                            ve: list[bool] = []
                            value = checked(node.attrs["value"], struct_expected=element,
                                            called_out=cv, effect_out=ve)
                            if linux and ie[0] and ve[0]:
                                code.extend([
                                    f"{pad}{{",
                                    f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                                    f"(uint64_t)({index_c}), UINT64_C({length}));",
                                    f"{pad}  struct htmlk_struct_{struct_name} htmlk_seq_1 = {value};",
                                    f"{pad}  {variables[base]}[htmlk_seq_0] = htmlk_seq_1;",
                                    f"{pad}}}"])
                            else:
                                code.append(f"{pad}{location} = {value};")
                            continue
                        field_type = struct_target_type(node, structs[struct_name],
                                                        field, f"{base}[index]")
                        if field_type not in SCALAR_TYPES:
                            # A whole nested member: one value written into
                            # every slot under its path (M2-UX25).
                            ve = []
                            value = checked(node.attrs["value"],
                                            struct_expected=struct_code(field_type),
                                            called_out=cv, effect_out=ve)
                            if linux and ie[0] and ve[0]:
                                code.extend([
                                    f"{pad}{{",
                                    f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                                    f"(uint64_t)({index_c}), UINT64_C({length}));",
                                    f"{pad}  struct htmlk_struct_{field_type} htmlk_seq_1 = {value};",
                                    f"{pad}  {scatter_name(struct_name, field)}"
                                    f"(&({variables[base]}[htmlk_seq_0]), htmlk_seq_1);",
                                    f"{pad}}}"])
                            else:
                                code.append(f"{pad}{scatter_name(struct_name, field)}"
                                            f"(&({location}), {value});")
                            continue
                        ve = []
                        value = checked(node.attrs["value"], expected_type=field_type,
                                        called_out=cv, effect_out=ve)
                        if linux and ie[0] and ve[0]:
                            code.extend([
                                f"{pad}{{",
                                f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                                f"(uint64_t)({index_c}), UINT64_C({length}));",
                                f"{pad}  {c_type(field_type)} htmlk_seq_1 = {value};",
                                f"{pad}  {variables[base]}[htmlk_seq_0]."
                                f"{struct_member(field)} = {struct_store(field_type, 'htmlk_seq_1')};",
                                f"{pad}}}"])
                        else:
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
                            value = checked(node.attrs["value"],
                                            struct_expected=resolve_types()[base])
                            code.append(f"{pad}{variables[base]} = {value};")
                            continue
                        code.append(f"{pad}{variables[base]} = "
                                    f"{checked(node.attrs['value'], expected_type=resolve_types()[base])};")
                    else:
                        struct_name = struct_details(resolve_types()[base])
                        if struct_name is None:
                            fail(node, f"variable {base!r} is not a struct; field access "
                                       f'needs <let name="{base}" type="StructName"/>')
                        field_type = struct_target_type(node, structs[struct_name],
                                                        field, base)
                        if field_type not in SCALAR_TYPES:
                            value = checked(node.attrs["value"],
                                            struct_expected=struct_code(field_type))
                            code.append(f"{pad}{scatter_name(struct_name, field)}"
                                        f"(&({variables[base]}), {value});")
                            continue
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
                    # Zero trips is a constant false guard; `< UINT64_C(0)`
                    # would trip GCC -Werror=type-limits in the generated C.
                    guard = f"{loop} < UINT64_C({count})" if count else "0"
                    code.append(f"{pad}for (uint64_t {loop} = 0;"
                                f" {guard}; ++{loop}) {{")
                    scopes.append({})
                    type_scopes.append({})
                    if node.source_tag == "for":
                        body_steps += weight * count
                        if kernel and body_steps > MAX_RUNTIME_STEPS:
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
                    count = int(node.attrs["max"]) if "max" in node.attrs else None
                    condition = checked(node.attrs["test"], boolean=True)
                    steps = count if count is not None else 1
                    body_steps += weight * steps  # guard evaluations
                    if kernel and body_steps > MAX_RUNTIME_STEPS:
                        fail(node, "function statement work budget exceeded")
                    if count is None:
                        code.append(f"{pad}while ({condition}) {{")
                    else:
                        loop = f"htmlk_repeat_{fn.name}_{loops}"
                        loops += 1
                        guard = (f"{loop} < UINT64_C({count}) && ({condition})"
                                 if count else "0")
                        code.append(f"{pad}for (uint64_t {loop} = 0;"
                                    f" {guard}; ++{loop}) {{")
                    scopes.append({})
                    type_scopes.append({})
                    emit(node.children, indent + 1, weight * steps)
                    scopes.pop()
                    type_scopes.pop()
                    code.append(f"{pad}}}")
                elif node.tag == "call":
                    value = checked(node.attrs["value"], statement_call=True)
                    code.append(f"{pad}{value};")
                elif node.tag == "return":
                    if fn.return_type == "void":
                        # Bare <return/>: return early with no value (void only).
                        code.append(f"{pad}return;")
                    else:
                        if struct_details(fn.return_type) is None:
                            value = checked(node.attrs["value"], expected_type=fn.return_type)
                        else:
                            value = checked(node.attrs["value"],
                                            struct_expected=fn.return_type)
                        code.append(f"{pad}return {value};")
                elif node.tag == "break":
                    code.append(f"{pad}break;")
                elif node.tag == "continue":
                    code.append(f"{pad}continue;")
                elif node.tag == "halt":
                    if not linux:  # pragma: no cover - parser refuses other targets
                        fail(node, "<halt> inside <function> is only supported on the Linux target")
                    text = node.attrs.get("code")
                    if text is None:
                        value = "UINT64_C(0)"
                    elif halt_code_literal(text):
                        value = f"UINT64_C({int(text)})"
                    else:
                        value = checked(text, expected_type="u64", halt_code=True)
                    code.append(f"{pad}htmlk_halt((uint64_t)({value}));")
                else:
                    fail(node, f"unsupported statement <{node.tag}> inside function")
        emit(fn.body, 1, 1)
        code.append("}")
        if recursive:
            arguments = ", ".join(f"htmlk_v_{arg}" for arg in fn.params)
            if result_type == "void":
                code += [
                    f"void htmlk_fn_{fn.name}({params}) {{",
                    f"  if (++htmlk_call_depth > UINT64_C({fn.max_depth})) htmlk_stack_overflow();",
                    f"  {symbol}({arguments});",
                    "  --htmlk_call_depth;",
                    "}",
                ]
            else:
                code += [
                    f"{result_type} htmlk_fn_{fn.name}({params}) {{",
                    f"  if (++htmlk_call_depth > UINT64_C({fn.max_depth})) htmlk_stack_overflow();",
                    f"  {result_type} htmlk_result = {symbol}({arguments});",
                    "  --htmlk_call_depth;",
                    "  return htmlk_result;",
                    "}",
                ]
        lines.extend(code)
        calls_by_function[fn.name] = calls_by_node

    return lines, function_costs(functions, calls_by_function, target=target)
