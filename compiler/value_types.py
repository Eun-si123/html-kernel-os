"""Internal value-type helpers: arrays, bytes buffers, structs and set targets.

These helpers own the one meaning of the symbolic internal type names
(``array:``, ``bytes:``, ``struct:``), bytes text literal decoding, <read> and
count= target validation, variable-free integer literal folding and <set>
target parsing. ``language.py`` re-exports every name here so sibling modules
keep importing from the canonical front end while ``language.py`` stays under
the 128 KiB browser compiler cap.
"""
from __future__ import annotations

import ast
import keyword
from typing import TYPE_CHECKING

if __package__:
    from .numeric_types import (
        BOOLEAN_TYPE as BOOL_TYPE, INTEGER_TYPE_SET as INT_TYPES,
        SIGNED_TYPES, c_type, width,
    )
else:
    from numeric_types import (
        BOOLEAN_TYPE as BOOL_TYPE, INTEGER_TYPE_SET as INT_TYPES,
        SIGNED_TYPES, c_type, width,
    )

if TYPE_CHECKING:
    if __package__:
        from .language import Node, StructDef
    else:
        from language import Node, StructDef


def _language_module():
    """The canonical front-end module, imported only when a helper runs."""
    if __package__:
        from . import language
    else:
        import language
    return language


def array_code(kind: str, length: int) -> str:
    """Internal-only symbolic type, never accepted as a user scalar type."""
    return f"array:{kind}:{length}"


def bytes_code(length: int) -> str:
    """Internal-only symbolic type of a fixed-length bytes buffer."""
    return f"bytes:{length}"


def is_bytes_kind(kind: str) -> bool:
    return kind.startswith("bytes:")


def bytes_is_ref(kind: str) -> bool:
    return kind == _language_module().BYTES_REF


def bytes_length(kind: str) -> int | None:
    """The capacity of a fixed bytes buffer type, or None otherwise."""
    lang = _language_module()
    if not kind.startswith("bytes:") or kind == lang.BYTES_REF:
        return None
    return int(kind[len("bytes:"):])


def bytes_used_as_number(name: str) -> str:
    """The one message for a bytes buffer read or used where a number belongs."""
    return (f"bytes buffer {name!r} requires an indexed byte; use {name}[index] "
            f"or <print value=\"{name}\" length=\"n\"/>")


def bytes_set_error(base: str) -> str:
    """The one message for a <set> that targets a bytes buffer."""
    return (f"bytes buffer {base!r} holds raw bytes, not a scalar or struct: "
            f"write one byte with <store name=\"{base}\" index=\"i\" "
            f"value=\"...\"/> and read {base}[index]")


def bytes_print_value_error(text: str) -> str:
    """The one message for a bytes <print> whose value= is not a buffer name."""
    return (f"<print length=...> needs the name of a declared bytes buffer in "
            f"value= (got {text!r}); write <print value=\"s\" length=\"n\"/>")


def bytes_index_out_of_bounds(constant: int, length: int) -> str:
    return (f"bytes index {constant} out of bounds for length {length} "
            f"(valid indexes are 0..{length - 1})")


def bytes_length_out_of_bounds(constant: int, length: int) -> str:
    return (f"bytes length {constant} out of bounds for length {length} "
            f"(valid lengths are 0..{length})")


def bytes_offset_out_of_bounds(constant: int, length: int) -> str:
    return (f"bytes print offset {constant} out of bounds for length {length} "
            f"(valid offsets are 0..{length})")


def bytes_slice_out_of_bounds(offset: int, count: int, length: int) -> str:
    return (f"bytes print offset {offset} with length {count} out of bounds "
            f"for length {length} (offset + length must be at most {length})")


def bytes_text_literal(node: Node) -> bytes:
    """Decode the text="..." literal of a bytes <let> into its UTF-8 bytes."""
    lang = _language_module()
    text = node.attrs["text"]
    out = bytearray()
    index = 0
    while index < len(text):
        character = text[index]
        if character != "\\":
            end = index
            while end < len(text) and text[end] != "\\":
                end += 1
            out.extend(text[index:end].encode("utf-8"))
            index = end
            continue
        if index + 1 == len(text):
            lang.fail(node, lang.BYTES_TEXT_TRAILING)
        escaped = text[index + 1]
        if escaped not in lang.BYTES_TEXT_ESCAPES:
            lang.fail(node, lang.BYTES_TEXT_ESCAPE_ERROR.format(escape="\\" + escaped))
        out.extend(lang.BYTES_TEXT_ESCAPES[escaped])
        index += 2
    return bytes(out)


def bytes_text_size(node: Node) -> int:
    """Encoded UTF-8 byte length of a bytes text="..." literal (validated)."""
    lang = _language_module()
    literal = bytes_text_literal(node)
    capacity = int(node.attrs["length"])
    if len(literal) > capacity:
        lang.fail(node, lang.BYTES_TEXT_TOO_LONG.format(size=len(literal), length=capacity))
    return len(literal)


def print_newline(node: Node) -> bool:
    """True unless <print newline="false"> was written (validated at parse)."""
    return node.attrs.get("newline", "true") != "false"


def print_stream(node: Node) -> str:
    """"stdout" (the default) or "stderr" (Linux only; validated at parse)."""
    return node.attrs.get("stream", "stdout")


def print_text_payload(node: Node) -> bytes:
    """The bytes a text <print> body emits: UTF-8 text plus its newline."""
    return ("".join(node.text) + ("\n" if print_newline(node) else "")).encode("utf-8")


def value_kind_text(kind: str) -> str:
    """What one declared binding's internal type reads as in a diagnostic."""
    if is_bytes_kind(kind):
        return "a bytes buffer"
    if array_details(kind) is not None:
        return "an array"
    struct_name = struct_details(kind)
    if struct_name is not None:
        return f"struct {struct_name}"
    return kind


def read_attr_name_error(attr: str, value: str) -> str:
    return (f"<read> {attr}= must be the plain name of a declared variable "
            f"(got {value!r}); write {attr}=\"name\", not an expression")


def read_into_undeclared(name: str) -> str:
    return (f"<read> into= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="bytes" length="64"/> before it')


def read_into_not_bytes(name: str, kind: str) -> str:
    return (f"<read> into= must name a declared bytes buffer; {name!r} is "
            f"{value_kind_text(kind)}, not a bytes buffer")


def read_count_undeclared(name: str) -> str:
    return (f"<read> count= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="u64" value="0"/> before it')


def read_count_not_u64(name: str, kind: str) -> str:
    return (f"<read> count= must name a declared u64 variable; {name!r} is "
            f"{value_kind_text(kind)}, not u64")


def read_eof_undeclared(name: str) -> str:
    return (f"<read> eof= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="bool" value="false"/> before it')


def read_eof_not_bool(name: str, kind: str) -> str:
    return (f"<read> eof= must name a declared bool variable; {name!r} is "
            f"{value_kind_text(kind)}, not bool")


def read_want_undeclared(name: str) -> str:
    return (f"<read> want= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="u64" value="0"/> before it')


def read_want_not_u64(name: str, kind: str) -> str:
    return (f"<read> want= must name a declared u64 variable; {name!r} is "
            f"{value_kind_text(kind)}, not u64")


def read_truncated_undeclared(name: str) -> str:
    return (f"<read> truncated= names {name!r}, which is not declared here; "
            f'declare <let name="{name}" type="bool" value="false"/> before it')


def read_truncated_not_bool(name: str, kind: str) -> str:
    return (f"<read> truncated= must name a declared bool variable; {name!r} "
            f"is {value_kind_text(kind)}, not bool")


def input_ok_name_error(value: str) -> str:
    return (f"<input> ok= must be the plain name of a declared bool variable "
            f"(got {value!r}); write ok=\"flag\", not an expression")


def input_ok_undeclared(name: str) -> str:
    return (f"<input> ok= names {name!r}, which is not declared here; declare "
            f'<let name="{name}" type="bool" value="false"/> before it')


def input_ok_not_bool(name: str, kind: str) -> str:
    return (f"<input> ok= must name a declared bool variable; {name!r} is "
            f"{value_kind_text(kind)}, not bool")


def check_input_ok(node: Node, types: dict[str, str]) -> str | None:
    """Validate one <input>'s optional ok= bool flag; return its name or None."""
    lang = _language_module()
    ok = node.attrs.get("ok")
    if ok is None:
        return None
    if ok not in types:
        lang.fail(node, input_ok_undeclared(ok))
    if types[ok] != "bool":
        lang.fail(node, input_ok_not_bool(ok, types[ok]))
    return ok


def check_bytes_count_target(node: Node, types: dict[str, str], buffer_name: str) -> str:
    """Validate a bytes text literal's count="n" u64 target (C and typed IR)."""
    lang = _language_module()
    count = node.attrs["count"]
    if count == buffer_name:
        lang.fail(node, f"<let> count= cannot name the bytes buffer {count!r} itself; "
                   "declare another u64 variable before it")
    if count not in types:
        lang.fail(node, f"<let> count= names {count!r}, which is not declared here; "
                   "declare a u64 variable before it")
    if types[count] != "u64":
        lang.fail(node, f"<let> count= must name a declared u64 variable; {count!r} is "
                   f"{value_kind_text(types[count])}, not u64")
    return count


def check_read_targets(node: Node, types: dict[str, str]) -> tuple[int | None, str, str | None, str | None, str | None]:
    """Validate one <read>'s names against a scope table; return its targets."""
    lang = _language_module()
    into = node.attrs["into"]
    if into not in types:
        lang.fail(node, read_into_undeclared(into))
    if not is_bytes_kind(types[into]):
        lang.fail(node, read_into_not_bytes(into, types[into]))
    capacity = bytes_length(types[into])
    count = node.attrs["count"]
    if count not in types:
        lang.fail(node, read_count_undeclared(count))
    if types[count] != "u64":
        lang.fail(node, read_count_not_u64(count, types[count]))
    eof = node.attrs.get("eof")
    if eof is not None:
        if eof not in types:
            lang.fail(node, read_eof_undeclared(eof))
        if types[eof] != "bool":
            lang.fail(node, read_eof_not_bool(eof, types[eof]))
    want = node.attrs.get("want")
    if want is not None:
        if want not in types:
            lang.fail(node, read_want_undeclared(want))
        if types[want] != "u64":
            lang.fail(node, read_want_not_u64(want, types[want]))
    truncated = node.attrs.get("truncated")
    if truncated is not None:
        if truncated not in types:
            lang.fail(node, read_truncated_undeclared(truncated))
        if types[truncated] != "bool":
            lang.fail(node, read_truncated_not_bool(truncated, types[truncated]))
    return capacity, count, eof, want, truncated


def literal_constant_u64(item: ast.AST) -> int | None:
    """Evaluate a variable-free integer literal expression, or None."""
    lang = _language_module()
    literals = ("literal", "negative_literal")

    def kind_of(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return "literal" if 0 <= node.value <= lang.UINT64_MAX else None
        if isinstance(node, ast.Call):
            if (isinstance(node.func, ast.Name) and len(node.args) == 1
                    and not node.keywords and node.func.id in INT_TYPES):
                if kind_of(node.args[0]) is not None:
                    return node.func.id
            return None
        if isinstance(node, ast.UnaryOp):
            inner = kind_of(node.operand)
            if inner is None or inner == BOOL_TYPE:
                return None
            if isinstance(node.op, ast.USub):
                if inner == "literal":
                    return "negative_literal"
                if inner == "negative_literal":
                    # A second negation flips the sign back: -(-256) is a
                    # positive literal chain and must reach the 0..255 bytes
                    # store check instead of folding to None.
                    return "literal"
                return inner if inner in ("i32", "i64") else None
            if isinstance(node.op, ast.UAdd):
                return inner
            if isinstance(node.op, ast.Invert):
                return inner if inner in ("literal", "u32", "u64") else None
            return None
        if isinstance(node, ast.BinOp):
            if type(node.op) not in (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
                                     ast.BitAnd, ast.BitOr, ast.BitXor,
                                     ast.LShift, ast.RShift):
                return None
            left, right = kind_of(node.left), kind_of(node.right)
            if left is None or right is None or left == BOOL_TYPE or right == BOOL_TYPE:
                return None
            if left not in literals and right not in literals and left != right:
                return None
            if left in literals and right in literals:
                result = ("negative_literal" if "negative_literal" in (left, right)
                          else "literal")
            else:
                result = left if left not in literals else right
            if (type(node.op) in (ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift)
                    and result in ("i32", "i64", "negative_literal")):
                return None
            return result
        return None

    def evaluate(node: ast.AST, preferred: str | None = None) -> int | None:
        inferred = kind_of(node)
        if inferred is None:
            return None
        typ = inferred if inferred not in literals else (
            preferred or ("i64" if inferred == "negative_literal" else "u64"))
        bits = width(typ)

        def wrap(value: int) -> int:
            value %= 1 << bits
            if typ in ("i32", "i64") and value >= 1 << (bits - 1):
                value -= 1 << bits
            return value

        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
                return wrap(-node.operand.value)
            if isinstance(node.op, ast.UAdd):
                return evaluate(node.operand, preferred)
            value = evaluate(node.operand, typ)
            if value is None:
                return None
            return wrap(-value if isinstance(node.op, ast.USub) else ~value)
        if isinstance(node, ast.Call):
            value = evaluate(node.args[0])
            return None if value is None else wrap(value)
        left = evaluate(node.left, typ)
        right = evaluate(node.right, typ)
        if left is None or right is None:
            return None
        op = type(node.op)
        if op in (ast.Div, ast.Mod):
            if right == 0:
                return None
            quotient = abs(left) // abs(right)
            if (left < 0) != (right < 0):
                quotient = -quotient
            return wrap(quotient if op is ast.Div else left - quotient * right)
        if op in (ast.LShift, ast.RShift):
            if right >= bits:
                return 0
            return wrap(left << right if op is ast.LShift else left >> right)
        operations = {ast.Add: lambda: left + right, ast.Sub: lambda: left - right,
                      ast.Mult: lambda: left * right, ast.BitAnd: lambda: left & right,
                      ast.BitOr: lambda: left | right, ast.BitXor: lambda: left ^ right}
        if op in operations:
            return wrap(operations[op]())
        return None

    return evaluate(item, "u64")


def element_code(declared: str) -> str:
    """The internal element type name of one array declaration.

    A scalar keeps its own name; a declared struct becomes the same symbolic
    struct type a <let> of that struct uses, so an array element is typed by
    exactly the table that types a struct variable.
    """
    return declared if declared in INT_TYPES else struct_code(declared)


def array_is_ref(kind: str) -> bool:
    return kind.startswith("array:") and kind.endswith(":*")


def array_details(kind: str) -> tuple[str, int] | None:
    lang = _language_module()
    if not kind.startswith("array:"):
        return None
    if kind.endswith(":*"):
        return kind[len("array:"):-2], lang.DYNAMIC_LENGTH
    element, _, length = kind[len("array:"):].rpartition(":")
    return element, int(length)


def struct_code(name: str) -> str:
    """Internal-only symbolic type for a declared value struct."""
    return f"struct:{name}"


def struct_details(kind: str) -> str | None:
    if not kind.startswith("struct:"):
        return None
    return kind.split(":", 1)[1]


def struct_member(field: str) -> str:
    """The generated C member name of one field slot.

    User field names never become C identifiers directly (``int``, ``__x``):
    a nested field keeps its dotted path joined with ``__``, so one struct
    stays a flat record of 8-byte slots.
    """
    return "htmlk_f_" + field.replace(".", "__")


def struct_path_error(definition: "StructDef", path: str) -> str:
    """The one message for a member path a declared struct does not have."""
    known = ", ".join(definition.leaf_paths())
    return (f"struct {definition.name} has no field {path!r}; it declares "
            f"{known}")


def leaf_not_struct_error(struct_name: str, path: str, leaf_type: str,
                         base: str) -> str:
    """The one message for a member path that walks through an integer field.

    Both front halves quote this text, so ``p.x.y`` reads the same way in the
    generated-C and the typed-IR path.
    """
    return (f"field {path!r} of struct {struct_name} is {leaf_type}, not a "
            f"struct; {base}.{path} has no fields")


def struct_target_type(node: Node, definition: "StructDef", path: str,
                       *symbol_text: str) -> str:
    """Resolve one member path to an integer field type or a struct member."""
    lang = _language_module()
    base = symbol_text[0] if symbol_text else path.split(".")[0]
    current = ""
    parts = path.split(".")
    for depth, part in enumerate(parts):
        current = part if not current else f"{current}.{part}"
        member_type = definition.member_type(current)
        if member_type is None:
            lang.fail(node, struct_path_error(definition, current))
        if member_type in lang.SCALAR_TYPES and depth != len(parts) - 1:
            lang.fail(node, leaf_not_struct_error(definition.name, current,
                                             member_type, base))
    return member_type


def nested_member_leaves(definition: "StructDef", path: str
                         ) -> tuple[tuple[str, str], ...]:
    """Every integer slot under one whole nested member, in declaration order."""
    prefix = path + "."
    return tuple((leaf_path[len(prefix):], leaf_type)
                 for leaf_path, leaf_type in definition.leaves
                 if leaf_path.startswith(prefix))


def nested_member_suffix(path: str) -> str:
    """One C identifier fragment for a whole nested member path (r.tl -> tl)."""
    return path.replace(".", "__")


def gather_name(struct_name: str, path: str) -> str:
    """The generated C helper that reads one whole nested member by value."""
    return f"htmlk_gather_{struct_name}_{nested_member_suffix(path)}"


def scatter_name(struct_name: str, path: str) -> str:
    """The generated C helper that writes one whole nested member by value."""
    return f"htmlk_scatter_{struct_name}_{nested_member_suffix(path)}"


def nested_member_source(struct_name: str, path: str, parent: str) -> str:
    """One whole nested member as a C value, read from its parent object."""
    return f"{gather_name(struct_name, path)}(&({parent}))"


def nested_member_helpers(structs: dict[str, "StructDef"]) -> list[str]:
    """C gather/scatter helpers for one whole nested struct member."""
    lines: list[str] = []
    for definition in structs.values():
        for path, member_type in definition.paths.items():
            if member_type in INT_TYPES or member_type not in structs:
                continue
            leaves = nested_member_leaves(definition, path)
            if not leaves:  # pragma: no cover - flatten_structs guarantees slots
                continue
            lines.append(f"/* M2-UX25: {definition.name}.{path} as one "
                         f"{member_type} value. */")
            lines.append(f"static inline struct htmlk_struct_{member_type} "
                         f"{gather_name(definition.name, path)}"
                         f"(const struct htmlk_struct_{definition.name} *source) {{")
            lines.append(f"  struct htmlk_struct_{member_type} value;")
            for suffix, _leaf_type in leaves:
                lines.append(f"  value.{struct_member(suffix)} = "
                             f"source->{struct_member(f'{path}.{suffix}')};")
            lines += ["  return value;", "}"]
            lines.append(f"static inline void "
                         f"{scatter_name(definition.name, path)}"
                         f"(struct htmlk_struct_{definition.name} *target, "
                         f"struct htmlk_struct_{member_type} value) {{")
            for suffix, _leaf_type in leaves:
                lines.append(f"  target->{struct_member(f'{path}.{suffix}')} = "
                             f"value.{struct_member(suffix)};")
            lines.append("}")
    return lines


def struct_eq_name(struct_name: str) -> str:
    """The generated C helper that compares two values of one declared struct."""
    return f"htmlk_struct_eq_{struct_name}"


def struct_equality_helpers(structs: dict[str, "StructDef"]) -> list[str]:
    """The generated C helpers that compare two whole struct values."""
    lines: list[str] = []
    for definition in structs.values():
        lines.append(f"/* M2-UX26: equality of one {definition.name} value, "
                     f"slot by slot. */")
        lines.append(f"static inline int {struct_eq_name(definition.name)}"
                     f"(struct htmlk_struct_{definition.name} left, "
                     f"struct htmlk_struct_{definition.name} right) {{")
        tests = [f"(left.{struct_member(path)} == right.{struct_member(path)})"
                 for path, _typ in definition.leaves]
        lines += ["  return " + "\n         && ".join(tests) + ";", "}"]
    return lines


def struct_cycle_error(chain: tuple[str, ...]) -> str:
    """A value struct that contains itself has no finite slot table."""
    return ("a struct type cannot contain itself by value: "
            + " -> ".join(chain)
            + "; a value struct nests as its fields' slots, so give one of "
              "these structs integer fields instead")


def struct_store(typ: str, value: str) -> str:
    """Store a checked value into a struct field's canonical 64-bit slot."""
    if typ in SIGNED_TYPES:
        return f"(uint64_t)(int64_t)({value})"
    return f"(uint64_t)({value})"


def struct_load(typ: str, raw: str) -> str:
    """Read a struct field's canonical slot as a C value of its own type."""
    if typ == "i32":
        return f"htmlk_from_bits_i32((uint32_t)({raw}))"
    if typ == "i64":
        return f"htmlk_from_bits_i64({raw})"
    if typ == "u32":
        return f"((uint32_t)({raw}))"
    return f"({raw})"


def c_declaration(kind: str, name: str) -> str:
    """The C declaration of one local or parameter of an internal type name."""
    lang = _language_module()
    if kind == lang.BYTES_REF:
        return f"struct htmlk_bytes {name}"
    if array_is_ref(kind):
        return f"struct htmlk_aref_{kind[len('array:'):-2]} {name}"
    struct_name = struct_details(kind)
    if struct_name is not None:
        return f"struct htmlk_struct_{struct_name} {name}"
    return f"{c_type(kind)} {name}"


def array_element(symbol: str, index_c: str, length: int) -> str:
    """One bounds-checked array element, shared by loads and stores."""
    return (f"{symbol}[htmlk_checked_index((uint64_t)({index_c}), "
            f"UINT64_C({length}))]")


def set_target(node: Node) -> tuple[str, str | None, str | None]:
    """Split a <set> target into a base name, an optional index and a field."""
    lang = _language_module()
    parsed = parse_set_target(node.attrs["name"])
    if parsed is None:  # pragma: no cover - the parser rejects this earlier
        lang.fail(node, SET_NAME_ERROR.format(name=node.attrs["name"]))
    return parsed


SET_NAME_ERROR = ("invalid variable name {name!r}; use a name, a struct field "
                  "name.field (nested: name.inner.field), or an array element "
                  "name[index].field")


def _split_set_target(text: str) -> tuple[str, str | None, str | None] | None:
    """Split a <set> target into (base, index, field) without the depth cap."""
    lang = _language_module()
    depth = 0
    field_at = -1
    for position, character in enumerate(text):
        if character == "[":
            depth += 1
        elif character == "]":
            depth -= 1
            if depth < 0:
                return None
        elif character == "." and depth == 0:
            # Split at the first top-level dot: the head is the base (name or
            # name[index]) and the field is the whole dotted member path.
            field_at = position
            break
    if depth != 0:
        return None
    head = text if field_at < 0 else text[:field_at]
    field = None if field_at < 0 else text[field_at + 1:]
    index: str | None = None
    if head.endswith("]"):
        opened = head.find("[")
        if opened <= 0:
            return None
        index = head[opened + 1:-1]
        head = head[:opened]
    if "[" in head or "]" in head or not head:
        return None
    if not lang.NAME.fullmatch(head) or keyword.iskeyword(head):
        return None
    if field is not None:
        # One dotted path of member names: p.x, p.inner.x, pts[i].inner.x. Each
        # component is one declared member, so the split itself adds no grammar.
        parts = field.split(".")
        if not all(lang.NAME.fullmatch(part) and not keyword.iskeyword(part)
                   for part in parts):
            return None
    if index is not None and not index.strip():
        return None
    return head, index, field


def parse_set_target(text: str, limit: int | None = None
                     ) -> tuple[str, str | None, str | None] | None:
    """Return (base, index source, field) or None when the target is malformed.

    ``limit`` is the target's struct nesting depth; the default is the largest
    any target accepts, since the parser has already applied the target's own.
    """
    parsed = _split_set_target(text)
    if parsed is None:
        return None
    field = parsed[2]
    if limit is None:
        limit = _language_module().MAX_LINUX_STRUCT_DEPTH
    if field is not None and len(field.split(".")) > limit:
        return None
    return parsed


def set_target_depth_error(text: str, limit: int | None = None) -> str | None:
    """Depth-overflow message for a well-formed <set> target, else None.

    Lets the parser tell a path that nests deeper than MAX_STRUCT_DEPTH (for
    example p.p.p.p.p.v through a 5-level struct) apart from an invalid name,
    so the diagnostic names the real problem instead of "invalid variable name".
    """
    parsed = _split_set_target(text)
    if parsed is None:
        return None
    field = parsed[2]
    if field is None:
        return None
    if limit is None:
        limit = _language_module().MAX_STRUCT_DEPTH
    if len(field.split(".")) <= limit:
        return None
    return f"{text} nests deeper than {limit} struct levels"
