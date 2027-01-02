#!/usr/bin/env python3
"""Compile an HTML-shaped systems language to x86-64 kernel or Linux C."""
from __future__ import annotations

import argparse
from pathlib import Path

if __package__:
    from .language import (BYTES_REF, BYTES_TYPE, CompileError, INPUT_KIND, MAX_RUNTIME_STEPS, Node,
                           MAX_ARRAY_LENGTH, READ_LINUX_ONLY, READ_MODES, SCALAR_TYPES,
                           array_code, array_details, array_element, array_is_ref,
                           bytes_code, bytes_length,
                           bytes_print_value_error, bytes_set_error, bytes_text_literal,
                           c_declaration, check_bytes_count_target, check_input_ok,
                           check_read_targets,
                           element_code, expression, fail,
                           HALT_CODE_TARGET_ERROR, halt_code_literal,
                           nested_member_helpers, parse, print_newline, print_stream,
                           print_text_payload,
                           scatter_name, set_target, struct_code, struct_details,
                           struct_equality_helpers, struct_member, struct_store,
                           struct_target_type, validate_name)
    from .function_codegen import compile_functions
    from .language import deep_recursion
    from .numeric_types import NOT_AN_ARRAY_STORE, c_type, c_helpers
else:
    from language import (BYTES_REF, BYTES_TYPE, CompileError, INPUT_KIND, MAX_RUNTIME_STEPS, Node,
                          MAX_ARRAY_LENGTH, READ_LINUX_ONLY, READ_MODES, SCALAR_TYPES,
                          array_code, array_details, array_element, array_is_ref,
                          bytes_code, bytes_length,
                          bytes_print_value_error, bytes_set_error, bytes_text_literal,
                          c_declaration, check_bytes_count_target, check_input_ok,
                          check_read_targets,
                          element_code, expression, fail,
                          HALT_CODE_TARGET_ERROR, halt_code_literal,
                          nested_member_helpers, parse, print_newline, print_stream,
                          print_text_payload,
                          scatter_name, set_target, struct_code, struct_details,
                          struct_equality_helpers, struct_member, struct_store,
                          struct_target_type, validate_name)
    from function_codegen import compile_functions
    from language import deep_recursion
    from numeric_types import NOT_AN_ARRAY_STORE, c_type, c_helpers


@deep_recursion
def compile_html(source: str, *, target: str = "kernel") -> str:
    if target not in ("kernel", "linux", "user"):
        raise CompileError(f"unknown compiler target {target!r}")
    parsed = parse(source, target=target)
    if target == "kernel" and parsed.root_form == "program":
        raise CompileError("<program><main> is for Linux or Ring3 user apps; "
                           "use <kernel><onboot> for native kernel code")
    program = parsed.statements
    functions = parsed.functions
    structs = parsed.structs
    contains_numeric_print = False
    contains_arrays = False
    contains_input = False
    contains_arg_input = False
    contains_read = False
    contains_read_bytes = False
    contains_read_trunc = False
    contains_stderr_numeric = False
    contains_bytes_offset = False
    needs_dynamic_halt = False

    def scan(nodes: list[Node]) -> None:
        nonlocal contains_numeric_print, contains_arrays, contains_input, contains_arg_input
        nonlocal contains_read, contains_stderr_numeric
        nonlocal contains_read_bytes, contains_read_trunc, contains_bytes_offset
        for node in nodes:
            contains_numeric_print |= (node.tag == "print"
                                       and "value" in node.attrs
                                       and "length" not in node.attrs)
            contains_stderr_numeric |= (node.tag == "print"
                                        and print_stream(node) == "stderr"
                                        and "value" in node.attrs
                                        and "length" not in node.attrs)
            contains_arrays |= (node.tag == "array"
                                or (node.tag == "let"
                                    and node.attrs.get("type") == BYTES_TYPE)
                                or (node.tag == "print" and "length" in node.attrs))
            contains_input |= node.tag == "input"
            contains_arg_input |= ((node.tag == "input" or node.tag == "read")
                                   and "arg" in node.attrs)
            contains_read |= node.tag == "read"
            contains_read_bytes |= (node.tag == "read"
                                    and node.attrs.get("mode") == "bytes")
            contains_read_trunc |= (node.tag == "read"
                                    and "truncated" in node.attrs)
            contains_bytes_offset |= (node.tag == "print"
                                      and "offset" in node.attrs)
            scan(node.children)
    scan(program)
    if target == "linux":
        # The dynamic exit helper is emitted only when a Linux program uses a
        # nested <halt> or a runtime <halt code="expr"/>; legacy programs keep
        # their generated C byte for byte.
        def halt_scan(nodes: list[Node], top_level: bool) -> None:
            nonlocal needs_dynamic_halt
            for position, node in enumerate(nodes):
                if node.tag == "halt":
                    text = node.attrs.get("code")
                    literal = text is None or halt_code_literal(text)
                    if not top_level or position != len(nodes) - 1 or not literal:
                        needs_dynamic_halt = True
                halt_scan(node.children, False)
        halt_scan(program, True)
        for fn in functions.values():
            halt_scan(fn.body, False)
    if target == "user":
        # One M2 grammar and typed expression checker across all targets.
        # M5-F2: bounded ASCII literal text is lowered into code-page RO
        # data; the kernel validates pointer + length before reading it.
        def ensure_bounded_reports(nodes: list[Node]) -> None:
            for node in nodes:
                if node.tag == "print" and "value" not in node.attrs:
                    payload = print_text_payload(node)
                    if len(payload) > 96 or any(b < 32 or b > 126 for b in payload[:-1]):
                        fail(node, "user text output allows only printable ASCII <=95 bytes")
                ensure_bounded_reports(node.children)
        ensure_bounded_reports(program)
        # Reports stream: the mandatory x2APIC CPU-time limit, not a fixed
        # report count, bounds a Ring3 run. The final unconditional top-level
        # print still guarantees an exit-ready report.
        if len(program) < 2 or program[-1].tag != "halt" or program[-2].tag != "print":
            raise CompileError("user target requires a final unconditional top-level <print> before <halt/>")
    if target == "kernel" and program and "code" in program[-1].attrs:
        fail(program[-1], HALT_CODE_TARGET_ERROR)
    for fn in functions.values():
        scan(fn.body)
    uses_bytes_ref = any(BYTES_REF in fn.param_types.values()
                         for fn in functions.values())
    aref_elements = sorted({kind[len("array:"):-2] for fn in functions.values()
                            for kind in fn.param_types.values() if array_is_ref(kind)})
    if uses_bytes_ref or aref_elements:
        contains_arrays = True

    lines = [
        "/* Generated from HTML Kernel language. x86-64 native C. */",
        "#include <stdint.h>",
        "#if !defined(__x86_64__)",
        '#error "x86_64 only"',
        "#endif",
    ]
    if target == "kernel":
        lines += [
        "static inline void io_outb(unsigned short port, unsigned char v) {",
        '  __asm__ volatile ("outb %0, %1" : : "a"(v), "Nd"(port));',
        "}",
        "static inline void serial_init(void) {",
        "  io_outb(0x3f9, 0x00); io_outb(0x3fb, 0x80);",
        "  io_outb(0x3f8, 0x03); io_outb(0x3f9, 0x00);",
        "  io_outb(0x3fb, 0x03); io_outb(0x3fa, 0xc7); io_outb(0x3fc, 0x0b);",
        "}",
        "#ifdef HTMLK_FB_CONSOLE",
        "extern void htmlk_fb_putchar(uint8_t v);",
        "#endif",
        "static inline void outb(unsigned char v) {",
        "  io_outb(0xe9, v); /* QEMU debugcon */",
        "  io_outb(0x3f8, v); /* COM1 */",
        "#ifdef HTMLK_FB_CONSOLE",
        "  htmlk_fb_putchar(v); /* real mapped Limine RGB framebuffer */",
        "#endif",
        "}",
        ]
    elif target == "linux":
        lines += [
            "#include <stdio.h>",
            "static inline void outb(unsigned char v) {",
            "  (void)putchar((int)v); /* Linux userspace stdout, NOT port I/O */",
            "}",
        ]
    else:
        lines += [
            "/* x86-64 CPL3 register-only int80 ABI; no raw I/O instructions. */",
            "static inline void htmlk_user_call(uint64_t id, uint64_t arg) {",
            '  __asm__ volatile ("int $0x80" :: "a"(id), "D"(arg) : "memory", "cc");',
            "}",
            "static inline void htmlk_user_call_text(const unsigned char *text, uint64_t size) {",
            '  __asm__ volatile ("int $0x80" :: "a"(UINT64_C(3)), "D"(text), "S"(size) : "memory", "cc");',
            "}",
            "static inline __attribute__((noreturn)) void htmlk_user_abort(void) {",
            "  htmlk_user_call(UINT64_C(99), UINT64_C(0));",
            '  __asm__ volatile ("ud2");',
            "  __builtin_unreachable();",
            "}",
        ]
    # Division and remainder must never invoke C undefined behavior. The
    # fault path is target-specific and deliberately does not silently return.
    if target == "kernel":
        lines += [
            "static inline __attribute__((noreturn)) void htmlk_divide_by_zero(void) {",
            "  const unsigned char msg[] = \"HTMLK_DIVIDE_BY_ZERO\\n\";",
            "  for (uint64_t i = 0; i < sizeof(msg) - 1; ++i) outb(msg[i]);",
            "#ifdef HTMLK_QEMU_TEST_EXIT",
            "  io_outb(0xf4, 0x11); /* QEMU failure exit, never success */",
            "#endif",
            '  __asm__ volatile ("cli");',
            '  for (;;) __asm__ volatile ("hlt");',
            "}",
        ]
    elif target == "linux":
        lines += [
            "#include <stdlib.h>",
            "static inline __attribute__((noreturn)) void htmlk_divide_by_zero(void) {",
            '  (void)fputs("HTMLK_DIVIDE_BY_ZERO\\n", stderr);',
            "  exit(65);",
            "}",
        ]
        if needs_dynamic_halt:
            lines += [
                "static inline __attribute__((noreturn)) void htmlk_halt(uint64_t code) {",
                "  int status = (int)(code & UINT64_C(255));",
                "  if (fflush(stdout) == EOF || ferror(stdout)) status = 1;",
                "  exit(status);",
                "}",
            ]
    if target == "user":
        lines += [
            "static inline __attribute__((noreturn)) void htmlk_divide_by_zero(void) {",
            "  htmlk_user_abort();",
            "}",
        ]
    if contains_arrays:
        if target == "kernel":
            lines += [
                "static inline __attribute__((noreturn)) void htmlk_array_bounds_fault(void) {",
                '  const unsigned char msg[] = "HTMLK_ARRAY_BOUNDS\\n";',
                "  for (uint64_t i = 0; i < sizeof(msg) - 1; ++i) outb(msg[i]);",
                "#ifdef HTMLK_QEMU_TEST_EXIT",
                "  io_outb(0xf4, 0x12); /* non-success QEMU exit 37 */",
                "#endif",
                '  __asm__ volatile ("cli");',
                '  for (;;) __asm__ volatile ("hlt");',
                "}",
            ]
        elif target == "linux":
            lines += [
                "static inline __attribute__((noreturn)) void htmlk_array_bounds_fault(void) {",
                '  (void)fputs("HTMLK_ARRAY_BOUNDS\\n", stderr);',
                "  exit(66);",
                "}",
            ]
        else:
            lines += [
                "static inline __attribute__((noreturn)) void htmlk_array_bounds_fault(void) {",
                "  htmlk_user_abort();",
                "}",
            ]
        lines += [
            "static inline uint64_t htmlk_checked_index(uint64_t index, uint64_t length) {",
            "  if (index >= length) htmlk_array_bounds_fault();",
            "  return index;",
            "}",
            "static inline uint64_t htmlk_checked_count(uint64_t count, uint64_t length) {",
            "  if (count > length) htmlk_array_bounds_fault();",
            "  return count;",
            "}",
        ]
        if contains_bytes_offset:
            # <print value="s" offset="k" length="n"/>: one slice guard. The
            # offset must fit the buffer and the count must fit what is left
            # after it, so s[offset + i] never reads past the buffer.
            lines += [
                "static inline uint64_t htmlk_checked_slice(uint64_t offset, uint64_t count, uint64_t length) {",
                "  if (offset > length) htmlk_array_bounds_fault();",
                "  if (count > length - offset) htmlk_array_bounds_fault();",
                "  return count;",
                "}",
            ]
    if contains_input or contains_read:
        # <input> and <read> are Linux-only (the parser refuses them elsewhere).
        # A token is read the same way by the generated C and the direct backend:
        # optional leading whitespace, optional '-', digits, then whitespace/end;
        # every grammar or range failure exits 67 with the same stderr marker,
        # unless <input ok="flag"> passes a non-NULL ok pointer: then a failure
        # stores 0 in *ok and returns 0 instead of exiting.
        # <read> shares that marker and the same whitespace predicate.
        lines += [
            "static inline __attribute__((noreturn)) void htmlk_input_error(const char *reason) {",
            '  (void)fputs("HTMLK_INPUT_ERROR: ", stderr);',
            "  (void)fputs(reason, stderr);",
            '  (void)fputs("\\n", stderr);',
            "  exit(67);",
            "}",
            "static inline uint64_t htmlk_input_fail(uint64_t *ok, const char *reason) {",
            "  if (ok != NULL) { *ok = UINT64_C(0); return UINT64_C(0); }",
            "  htmlk_input_error(reason);",
            "}",
            "static inline int htmlk_input_space(int c) {",
            "  return c == 32 || (c >= 9 && c <= 13);",
            "}",
            "static inline void htmlk_input_feed(uint64_t *magnitude, unsigned *flags, int c) {",
            "  if (c == 45 && (*flags & 3u) == 0u) {",
            "    *flags |= 1u;",
            "  } else if (c >= 48 && c <= 57) {",
            "    unsigned digit = (unsigned)(c - 48);",
            "    *flags |= 2u;",
            "    if ((*flags & 8u) == 0u) {",
            "      if (*magnitude > UINT64_C(1844674407370955161) ||",
            "          (*magnitude == UINT64_C(1844674407370955161) && digit > 5u)) {",
            "        *flags |= 8u;",
            "      } else {",
            "        *magnitude = *magnitude * UINT64_C(10) + digit;",
            "      }",
            "    }",
            "  } else {",
            "    *flags |= 4u;",
            "  }",
            "}",
            "static inline uint64_t htmlk_input_finish(uint64_t magnitude, unsigned flags, unsigned kind, uint64_t *ok) {",
            "  if ((flags & 4u) != 0u || (flags & 2u) == 0u) return htmlk_input_fail(ok, \"INVALID_TOKEN\");",
            "  if ((flags & 8u) != 0u) return htmlk_input_fail(ok, \"OUT_OF_RANGE\");",
            "  if (kind == 0u) {",
            "    if ((flags & 1u) != 0u || magnitude > UINT64_C(4294967295)) return htmlk_input_fail(ok, \"OUT_OF_RANGE\");",
            "    if (ok != NULL) *ok = UINT64_C(1);",
            "    return magnitude;",
            "  }",
            "  if (kind == 1u) {",
            "    if ((flags & 1u) != 0u) return htmlk_input_fail(ok, \"OUT_OF_RANGE\");",
            "    if (ok != NULL) *ok = UINT64_C(1);",
            "    return magnitude;",
            "  }",
            "  if (kind == 4u) {",
            "    if ((flags & 1u) != 0u || magnitude > UINT64_C(1)) return htmlk_input_fail(ok, \"OUT_OF_RANGE\");",
            "    if (ok != NULL) *ok = UINT64_C(1);",
            "    return magnitude;",
            "  }",
            "  if (kind == 2u) {",
            "    if (magnitude > ((flags & 1u) != 0u ? UINT64_C(2147483648) : UINT64_C(2147483647))) return htmlk_input_fail(ok, \"OUT_OF_RANGE\");",
            "  } else {",
            "    if (magnitude > ((flags & 1u) != 0u ? UINT64_C(9223372036854775808) : UINT64_C(9223372036854775807))) return htmlk_input_fail(ok, \"OUT_OF_RANGE\");",
            "  }",
            "  if (ok != NULL) *ok = UINT64_C(1);",
            "  return (flags & 1u) != 0u ? UINT64_C(0) - magnitude : magnitude;",
            "}",
            "static inline uint64_t htmlk_input_number_stdin(unsigned kind, uint64_t *ok) {",
            "  int c;",
            "  unsigned flags = 0;",
            "  uint64_t magnitude = 0;",
            "  (void)fflush(stdout);",
            "  do {",
            "    c = getchar();",
            "    if (c == EOF) return htmlk_input_fail(ok, \"EOF\");",
            "  } while (htmlk_input_space(c));",
            "  for (;;) {",
            "    htmlk_input_feed(&magnitude, &flags, c);",
            "    c = getchar();",
            "    if (c == EOF || htmlk_input_space(c)) break;",
            "  }",
            "  return htmlk_input_finish(magnitude, flags, kind, ok);",
            "}",
        ]
        if contains_arg_input:
            lines += [
                "static int htmlk_argc;",
                "static char **htmlk_argv;",
                "static inline uint64_t htmlk_input_number_arg(uint64_t index, unsigned kind, uint64_t *ok) {",
                "  unsigned flags = 0;",
                "  uint64_t magnitude = 0;",
                "  const char *p;",
                "  if (index >= (uint64_t)(unsigned)htmlk_argc) return htmlk_input_fail(ok, \"MISSING_ARG\");",
                "  p = htmlk_argv[index];",
                "  while (htmlk_input_space((unsigned char)*p)) ++p;",
                "  if (*p == 0) return htmlk_input_fail(ok, \"INVALID_TOKEN\");",
                "  for (;;) {",
                "    htmlk_input_feed(&magnitude, &flags, (unsigned char)*p);",
                "    ++p;",
                "    if (*p == 0) break;",
                "    if (htmlk_input_space((unsigned char)*p)) {",
                "      ++p;",
                "      while (*p != 0) {",
                "        if (!htmlk_input_space((unsigned char)*p)) { flags |= 4u; break; }",
                "        ++p;",
                "      }",
                "      break;",
                "    }",
                "  }",
                "  return htmlk_input_finish(magnitude, flags, kind, ok);",
                "}",
            ]
        if contains_read:
            # <read into="buf" count="n" mode="line|word" eof="done"/>: one line
            # or word of stdin into a fixed bytes buffer, byte-for-byte the same
            # state machine as the direct backend's read_line/read_word helpers.
            # done==NULL means EOF before any content byte is the exit-67 EOF
            # failure; otherwise *done is 1 on that EOF sentinel and 0 after any
            # line/word (including an empty line). Exceeding the capacity is
            # always OUT_OF_RANGE with exit 67.
            lines += [
                "static inline uint64_t htmlk_read_line(uint8_t *buf, uint64_t cap, uint64_t *done) {",
                "  uint64_t n = 0;",
                "  int pushed = -1;",
                "  int c;",
                "  (void)fflush(stdout);",
                "  for (;;) {",
                "    if (pushed >= 0) {",
                "      c = pushed; pushed = -1;",
                "    } else {",
                "      c = getchar();",
                "    }",
                "    if (c == EOF) {",
                "      if (n == 0) {",
                "        if (done != NULL) { *done = UINT64_C(1); return 0; }",
                '        htmlk_input_error("EOF");',
                "      }",
                "      break;",
                "    }",
                "    if (c == 10) break;",
                "    if (c == 13) {",
                "      int next = getchar();",
                "      if (next == 10) break;",
                "      if (n >= cap) htmlk_input_error(\"OUT_OF_RANGE\");",
                "      buf[n++] = (uint8_t)13;",
                "      if (next == EOF) break;",
                "      pushed = next;",
                "      continue;",
                "    }",
                "    if (n >= cap) htmlk_input_error(\"OUT_OF_RANGE\");",
                "    buf[n++] = (uint8_t)c;",
                "  }",
                "  if (done != NULL) *done = UINT64_C(0);",
                "  return n;",
                "}",
                "static inline uint64_t htmlk_read_word(uint8_t *buf, uint64_t cap, uint64_t *done) {",
                "  uint64_t n = 0;",
                "  int c;",
                "  (void)fflush(stdout);",
                "  do {",
                "    c = getchar();",
                "    if (c == EOF) {",
                "      if (done != NULL) { *done = UINT64_C(1); return 0; }",
                '      htmlk_input_error("EOF");',
                "    }",
                "  } while (htmlk_input_space(c));",
                "  for (;;) {",
                "    if (n >= cap) htmlk_input_error(\"OUT_OF_RANGE\");",
                "    buf[n++] = (uint8_t)c;",
                "    c = getchar();",
                "    if (c == EOF || htmlk_input_space(c)) break;",
                "  }",
                "  if (done != NULL) *done = UINT64_C(0);",
                "  return n;",
                "}",
            ]
            if contains_arg_input:
                # <read into="buf" count="n" arg="k"/>: copy argv[k]'s raw bytes
                # (without the terminating NUL) into the buffer. flush(stdout)
                # first so pending output precedes any exit-67 stderr marker,
                # exactly like the direct backend's read_arg helper.
                lines += [
                    "static inline uint64_t htmlk_read_arg(uint64_t index, uint8_t *buf, uint64_t cap) {",
                    "  uint64_t length = 0;",
                    "  const char *p;",
                    "  (void)fflush(stdout);",
                    '  if (index >= (uint64_t)(unsigned)htmlk_argc) htmlk_input_error("MISSING_ARG");',
                    "  p = htmlk_argv[index];",
                    "  while (p[length] != 0) ++length;",
                    '  if (length > cap) htmlk_input_error("OUT_OF_RANGE");',
                    "  for (uint64_t i = 0; i < length; ++i) buf[i] = (uint8_t)p[i];",
                    "  return length;",
                    "}",
                ]
            if contains_read_bytes:
                # <read into="buf" count="n" mode="bytes" want="limit"/>: copy
                # up to want raw stdin bytes into the buffer unchanged (NUL, LF,
                # CR and 0x80..0xFF included). want > cap exits 67 with
                # OUT_OF_RANGE before consuming stdin; want == 0 reads nothing
                # and reports done=false. EOF before any byte is done=true with
                # eof= or the exit-67 EOF failure; a partial read is done=false.
                lines += [
                    "static inline uint64_t htmlk_read_bytes(uint8_t *buf, uint64_t cap, uint64_t want, uint64_t *done) {",
                    "  uint64_t n = 0;",
                    "  int c;",
                    "  (void)fflush(stdout);",
                    '  if (want > cap) htmlk_input_error("OUT_OF_RANGE");',
                    "  if (want == 0) {",
                    "    if (done != NULL) *done = UINT64_C(0);",
                    "    return 0;",
                    "  }",
                    "  while (n < want) {",
                    "    c = getchar();",
                    "    if (c == EOF) {",
                    "      if (n == 0) {",
                    "        if (done != NULL) { *done = UINT64_C(1); return 0; }",
                    '        htmlk_input_error("EOF");',
                    "      }",
                    "      break;",
                    "    }",
                    "    buf[n++] = (uint8_t)c;",
                    "  }",
                    "  if (done != NULL) *done = UINT64_C(0);",
                    "  return n;",
                    "}",
                ]
            if contains_read_trunc:
                # <read into="buf" count="n" mode="line" truncated="cut"/>: the
                # same line state machine as htmlk_read_line, but a content byte
                # beyond cap fills the buffer to cap, sets *truncated=1 and
                # discards the rest of the line through its LF/CRLF/EOF so the
                # next read starts on the next line. A line of exactly cap bytes
                # followed by LF/CRLF/EOF is not truncated.
                lines += [
                    "static inline uint64_t htmlk_read_line_trunc(uint8_t *buf, uint64_t cap, uint64_t *done, uint64_t *truncated) {",
                    "  uint64_t n = 0;",
                    "  uint64_t cut = 0;",
                    "  int pushed = -1;",
                    "  int c;",
                    "  (void)fflush(stdout);",
                    "  for (;;) {",
                    "    if (pushed >= 0) {",
                    "      c = pushed; pushed = -1;",
                    "    } else {",
                    "      c = getchar();",
                    "    }",
                    "    if (c == EOF) {",
                    "      if (n == 0) {",
                    "        if (done != NULL) {",
                    "          *done = UINT64_C(1);",
                    "          if (truncated != NULL) *truncated = UINT64_C(0);",
                    "          return 0;",
                    "        }",
                    '        htmlk_input_error("EOF");',
                    "      }",
                    "      break;",
                    "    }",
                    "    if (c == 10) break;",
                    "    if (c == 13) {",
                    "      int next = getchar();",
                    "      if (next == 10) break;",
                    "      if (!cut) {",
                    "        if (n >= cap) cut = 1;",
                    "        else buf[n++] = (uint8_t)13;",
                    "      }",
                    "      if (next == EOF) break;",
                    "      pushed = next;",
                    "      continue;",
                    "    }",
                    "    if (!cut) {",
                    "      if (n >= cap) cut = 1;",
                    "      else buf[n++] = (uint8_t)c;",
                    "    }",
                    "  }",
                    "  if (done != NULL) *done = UINT64_C(0);",
                    "  if (truncated != NULL) *truncated = cut;",
                    "  return n;",
                    "}",
                ]
    lines.extend(c_helpers())
    for definition in structs.values():
        # Every field keeps one 8-byte slot holding its canonical value form
        # (unsigned zero-extended, signed sign-extended), which is exactly the
        # layout the direct machine-code backend uses.
        slots = " ".join(f"uint64_t {struct_member(field)};"
                         for field, _typ in definition.fields)
        lines += [f"/* <struct name=\"{definition.name}\"> */",
                  f"struct htmlk_struct_{definition.name} {{ {slots} }};"]
    lines.extend(nested_member_helpers(structs))
    # M2-UX26: one equality helper per declared struct, emitted beside the
    # nested-member helpers so every C target compares values the same way.
    lines.extend(struct_equality_helpers(structs))
    if contains_numeric_print and target != "user":
        lines += [
            # The trailing newline is part of the default print; the _raw form
            # is the newline="false" variant. static inline keeps every helper
            # warning-free under -Werror even when one variant is unused.
            "static inline void htmlk_print_u64_raw(uint64_t value) {",
            "  unsigned char buffer[20];",
            "  unsigned count = 0;",
            "  do {",
            "    buffer[count++] = (unsigned char)('0' + (value % UINT64_C(10)));",
            "    value /= UINT64_C(10);",
            "  } while (value != 0);",
            "  while (count) outb(buffer[--count]);",
            "}",
            "static inline void htmlk_print_u64(uint64_t value) {",
            "  htmlk_print_u64_raw(value);",
            "  outb(10);",
            "}",
            "static inline void htmlk_print_i64_raw(int64_t value) {",
            "  if (value < 0) {",
            "    outb('-');",
            "    htmlk_print_u64_raw(UINT64_C(0) - (uint64_t)value);",
            "  } else {",
            "    htmlk_print_u64_raw((uint64_t)value);",
            "  }",
            "}",
            "static inline void htmlk_print_i64(int64_t value) {",
            "  htmlk_print_i64_raw(value);",
            "  outb(10);",
            "}",
        ]
    if contains_stderr_numeric and target == "linux":
        # stream="stderr" numeric output: the caller flushes stdout first so
        # interleaved stdout/stderr bytes match the direct backend's fd writes.
        lines += [
            "static inline void htmlk_eprint_u64_raw(uint64_t value) {",
            "  unsigned char buffer[20];",
            "  unsigned count = 0;",
            "  do {",
            "    buffer[count++] = (unsigned char)('0' + (value % UINT64_C(10)));",
            "    value /= UINT64_C(10);",
            "  } while (value != 0);",
            "  while (count) (void)fputc((int)buffer[--count], stderr);",
            "}",
            "static inline void htmlk_eprint_u64(uint64_t value) {",
            "  htmlk_eprint_u64_raw(value);",
            "  (void)fputc(10, stderr);",
            "}",
            "static inline void htmlk_eprint_i64_raw(int64_t value) {",
            "  if (value < 0) {",
            "    (void)fputc('-', stderr);",
            "    htmlk_eprint_u64_raw(UINT64_C(0) - (uint64_t)value);",
            "  } else {",
            "    htmlk_eprint_u64_raw((uint64_t)value);",
            "  }",
            "}",
            "static inline void htmlk_eprint_i64(int64_t value) {",
            "  htmlk_eprint_i64_raw(value);",
            "  (void)fputc(10, stderr);",
            "}",
        ]
    if uses_bytes_ref:
        lines += [
            "struct htmlk_bytes { uint8_t *data; uint64_t len; };",
            "static inline struct htmlk_bytes htmlk_bytes_make(uint8_t *data, uint64_t len) {",
            "  struct htmlk_bytes view;",
            "  view.data = data;",
            "  view.len = len;",
            "  return view;",
            "}",
        ]
    for aref in aref_elements:
        ctype = c_type(aref)
        lines += [
            f"struct htmlk_aref_{aref} {{ {ctype} *data; uint64_t len; }};",
            f"static inline struct htmlk_aref_{aref} htmlk_aref_{aref}_make({ctype} *data, uint64_t len) {{",
            f"  struct htmlk_aref_{aref} view;",
            "  view.data = data;",
            "  view.len = len;",
            "  return view;",
            "}",
        ]
    if target == "linux" and any(fn.recursive and fn.max_depth > 0
                                 for fn in functions.values()):
        lines += [
            "static uint64_t htmlk_call_depth = 0;",
            "static inline __attribute__((noreturn)) void htmlk_stack_overflow(void) {",
            "  (void)fflush(stdout);",
            '  (void)fputs("HTMLK_STACK_OVERFLOW\\n", stderr);',
            "  exit(68);",
            "}",
        ]
    definitions, costs = compile_functions(functions, structs, target=target)
    lines.extend(definitions)
    lines.append("void kernel_main(void) {" if target == "kernel" else
                 ("int main(int argc, char **argv) {" if contains_arg_input else
                  "int main(void) {") if target == "linux" else
                 "__attribute__((noreturn)) void htmlk_user_main(void) {")
    if target == "linux" and contains_arg_input:
        lines += ["  htmlk_argc = argc;", "  htmlk_argv = argv;"]
    if target == "kernel":
        lines.append("  serial_init();")
    elif target == "user":
        lines += [
            "  volatile uint64_t htmlk_user_stack_probe = UINT64_C(0x1234);",
            "  if (htmlk_user_stack_probe != UINT64_C(0x1234)) htmlk_user_abort();",
            "  htmlk_user_call(UINT64_C(0), htmlk_user_stack_probe);",
        ]
    scopes: list[dict[str, str]] = [{}]
    type_scopes: list[dict[str, str]] = [{}]
    binding_id = 0
    loop_id = 0

    def resolve(scopes: list[dict[str, str]]) -> dict[str, str]:
        return {name: value for scope in scopes for name, value in scope.items()}

    def bind(name: str, typ: str) -> str:
        nonlocal binding_id
        # User bindings and compiler helpers occupy disjoint C namespaces.
        symbol = f"htmlk_v_{name}" if len(scopes) == 1 else f"htmlk_block_{binding_id}"
        binding_id += 1
        scopes[-1][name] = symbol
        type_scopes[-1][name] = typ
        return symbol

    def block(nodes: list[Node], indent: int, multiplier: int,
              index: tuple[str, str] | None = None) -> None:
        scopes.append({})
        type_scopes.append({})
        try:
            if index is not None:
                symbol = bind(index[0], "u64")
                pad = "  " * indent
                lines.extend((f"{pad}uint64_t {symbol} = {index[1]};", f"{pad}(void){symbol};"))
            statements(nodes, indent, multiplier)
        finally:
            scopes.pop()
            type_scopes.pop()
    work_done = 0

    def statements(nodes: list[Node], indent: int = 1, multiplier: int = 1) -> None:
        nonlocal loop_id, work_done
        pad = "  " * indent
        for node in nodes:
            tag = node.tag
            work_done += multiplier
            if target == "kernel" and work_done > MAX_RUNTIME_STEPS:
                fail(node, "runtime statement budget exceeded")

            def checked(source: str, *, boolean: bool = False,
                        expected_type: str | None = None,
                        type_out: list[str] | None = None,
                        struct_expected: str | None = None,
                        evaluations: int = 1,
                        byte_store: bool = False,
                        halt_code: bool = False,
                        statement_call: bool = False,
                        called_out: list[str] | None = None,
                        effect_out: list[bool] | None = None) -> str:
                nonlocal work_done
                called: list[str] = []
                result = expression(source, node, resolve(scopes),
                                    boolean=boolean, functions=functions, calls=called,
                                    variable_types=resolve(type_scopes), expected_type=expected_type,
                                    type_out=type_out, structs=structs,
                                    struct_expected=struct_expected, byte_store=byte_store,
                                    halt_code=halt_code,
                                    sequence=target == "linux", statement_call=statement_call,
                                    effect_out=effect_out)
                if called_out is not None:
                    called_out.extend(called)
                work_done += multiplier * evaluations * sum(costs[name] for name in called)
                if target == "kernel" and work_done > MAX_RUNTIME_STEPS:
                    fail(node, "expanded function work budget exceeded")
                return result

            def checked_index(source: str, length: int, label: str = "array",
                              called_out: list[str] | None = None,
                              effect_out: list[bool] | None = None) -> str:
                """Type-check one array or bytes index with the same rule as a load."""
                nonlocal work_done
                called: list[str] = []
                text = expression(source, node, resolve(scopes), functions=functions,
                                  calls=called,
                                  variable_types=resolve(type_scopes), structs=structs,
                                  index_only=length, index_label=label,
                                  sequence=target == "linux", effect_out=effect_out)
                if called_out is not None:
                    called_out.extend(called)
                work_done += multiplier * sum(costs[name] for name in called)
                if target == "kernel" and work_done > MAX_RUNTIME_STEPS:
                    fail(node, "expanded function work budget exceeded")
                return text

            def checked_count(source: str, capacity: int,
                              called_out: list[str] | None = None,
                              effect_out: list[bool] | None = None) -> str:
                """Type-check one raw-bytes print length against the buffer size."""
                nonlocal work_done
                called: list[str] = []
                text = expression(source, node, resolve(scopes), functions=functions,
                                  calls=called,
                                  variable_types=resolve(type_scopes), structs=structs,
                                  count_only=capacity, sequence=target == "linux",
                                  effect_out=effect_out)
                if called_out is not None:
                    called_out.extend(called)
                work_done += multiplier * sum(costs[name] for name in called)
                if target == "kernel" and work_done > MAX_RUNTIME_STEPS:
                    fail(node, "expanded function work budget exceeded")
                return text

            def checked_slice(offset_source: str, count_source: str,
                              capacity: int) -> tuple[str, str]:
                """Type-check one raw-bytes print slice against the buffer size."""
                nonlocal work_done
                called: list[str] = []
                count = expression(count_source, node, resolve(scopes), functions=functions,
                                   calls=called,
                                   variable_types=resolve(type_scopes), structs=structs,
                                   count_only=capacity, slice_offset=offset_source,
                                   sequence=target == "linux")
                offset = expression(offset_source, node, resolve(scopes), functions=functions,
                                    calls=called,
                                    variable_types=resolve(type_scopes), structs=structs,
                                    offset_only=capacity, sequence=target == "linux")
                work_done += multiplier * sum(costs[name] for name in called)
                if target == "kernel" and work_done > MAX_RUNTIME_STEPS:
                    fail(node, "expanded function work budget exceeded")
                return offset, count
            if tag == "print":
                newline = print_newline(node)
                stderr = print_stream(node) == "stderr"
                if "length" in node.attrs:
                    # Linux-only raw byte output from a declared bytes buffer:
                    # <print value="s" length="n"/> writes n bytes (0..capacity)
                    # followed by a newline unless newline="false". With
                    # offset="k" the slice s[k .. k+n) is written instead.
                    base = node.attrs.get("value", "").strip()
                    types = resolve(type_scopes)
                    capacity = bytes_length(types.get(base, "")) if base else None
                    if capacity is None:
                        fail(node, bytes_print_value_error(node.attrs.get("value", "")))
                    symbol = resolve(scopes)[base]
                    if "offset" in node.attrs:
                        offset, count = checked_slice(node.attrs["offset"],
                                                      node.attrs["length"], capacity)
                        setup = [
                            f"{pad}  uint64_t htmlk_offset = (uint64_t)({offset});",
                            f"{pad}  uint64_t htmlk_bytes = htmlk_checked_slice(htmlk_offset, "
                            f"(uint64_t)({count}), UINT64_C({capacity}));",
                        ]
                        byte = f"{symbol}[htmlk_offset + htmlk_byte]"
                    else:
                        count = checked_count(node.attrs["length"], capacity)
                        setup = [
                            f"{pad}  uint64_t htmlk_bytes = htmlk_checked_count((uint64_t)({count}), "
                            f"UINT64_C({capacity}));",
                        ]
                        byte = f"{symbol}[htmlk_byte]"
                    if stderr:
                        tail = f"\n{pad}  (void)fputc(10, stderr);" if newline else ""
                        lines.extend([
                            f"{pad}{{",
                            *setup,
                            f"{pad}  (void)fflush(stdout);",
                            f"{pad}  for (uint64_t htmlk_byte = 0; htmlk_byte < htmlk_bytes; "
                            f"++htmlk_byte) (void)fputc((int){byte}, stderr);" + tail,
                            f"{pad}}}",
                        ])
                    else:
                        tail = f"\n{pad}  outb(10);" if newline else ""
                        lines.extend([
                            f"{pad}{{",
                            *setup,
                            f"{pad}  for (uint64_t htmlk_byte = 0; htmlk_byte < htmlk_bytes; "
                            f"++htmlk_byte) outb({byte});" + tail,
                            f"{pad}}}",
                        ])
                    continue
                if "value" in node.attrs:
                    detected: list[str] = []
                    value = checked(node.attrs["value"], type_out=detected)
                    if target == "user":
                        # Signed values use the explicit signed-report ABI.
                        # Conversion through int64_t sign-extends i32; unsigned
                        # conversion preserves bits without signed overflow.
                        if detected[0] in {"i32", "i64"}:
                            lines.append(f"{pad}htmlk_user_call(UINT64_C(4), (uint64_t)(int64_t)({value}));")
                        else:
                            lines.append(f"{pad}htmlk_user_call(UINT64_C(2), (uint64_t)({value}));")
                    elif stderr:
                        suffix = "" if newline else "_raw"
                        helper = ("htmlk_eprint_i64" if detected[0] in {"i32", "i64"}
                                  else "htmlk_eprint_u64")
                        lines.append(f"{pad}(void)fflush(stdout);")
                        if helper == "htmlk_eprint_i64":
                            lines.append(f"{pad}{helper}{suffix}((int64_t)({value}));")
                        else:
                            lines.append(f"{pad}{helper}{suffix}({value});")
                    else:
                        suffix = "" if newline else "_raw"
                        helper = "htmlk_print_i64" if detected[0] in {"i32", "i64"} else "htmlk_print_u64"
                        if helper == "htmlk_print_i64":
                            lines.append(f"{pad}{helper}{suffix}((int64_t)({value}));")
                        else:
                            lines.append(f"{pad}{helper}{suffix}({value});")
                else:
                    data = ", ".join(f"0x{b:02x}" for b in print_text_payload(node))
                    if target == "user":
                        lines.extend([
                            f"{pad}{{",
                            f"{pad}  static const unsigned char message[] = {{{data}}};",
                            f"{pad}  htmlk_user_call_text(message, sizeof(message));",
                            f"{pad}}}",
                        ])
                    elif stderr:
                        lines.extend([
                            f"{pad}{{",
                            f"{pad}  static const unsigned char message[] = {{{data}}};",
                            f"{pad}  (void)fflush(stdout);",
                            f"{pad}  (void)fwrite(message, 1, sizeof(message), stderr);",
                            f"{pad}}}",
                        ])
                    else:
                        lines.extend([
                            f"{pad}{{",
                            f"{pad}  const unsigned char message[] = {{{data}}};",
                            f"{pad}  for (uint64_t i = 0; i < sizeof(message); ++i) outb(message[i]);",
                            f"{pad}}}",
                        ])
            elif tag == "call":
                called: list[str] = []
                value = checked(node.attrs["value"], statement_call=True, called_out=called)
                lines.append(f"{pad}{value};")
            elif tag == "let":
                name = validate_name(node)
                if name in scopes[-1]:
                    fail(node, f"variable {name!r} is already declared in this scope")
                declared = node.attrs.get("type")
                if declared == BYTES_TYPE:
                    # Fixed-length stack byte buffer (Linux only, parser-gated).
                    size = int(node.attrs["length"])
                    count_name = (check_bytes_count_target(node, resolve(type_scopes), name)
                                  if "count" in node.attrs else None)
                    symbol = bind(name, bytes_code(size))
                    initial = bytes_text_literal(node) if "text" in node.attrs else b""
                    # C zero-fills the unfilled tail of a partial initializer.
                    values = ", ".join(str(b) for b in initial) if initial else "0"
                    lines.append(f"{pad}uint8_t {symbol}[{size}] = {{{values}}};")
                    lines.append(f"{pad}(void){symbol};")
                    if count_name is not None:
                        # count="n": the encoded UTF-8 byte length of the literal.
                        lines.append(f"{pad}{resolve(scopes)[count_name]} = "
                                     f"UINT64_C({len(initial)});")
                    continue
                if declared is not None and declared not in SCALAR_TYPES:
                    definition = structs.get(declared)
                    if definition is None:
                        fail(node, f"unknown struct type {declared!r}; "
                                   f'declare <struct name="{declared}"> first')
                    symbol = bind(name, struct_code(declared))
                    if "value" in node.attrs:
                        # A struct value is copied in at the declaration, the
                        # same aggregate copy C performs for a struct
                        # initialiser; no field-by-field guess is involved.
                        value = checked(node.attrs["value"],
                                        struct_expected=struct_code(declared))
                        lines.append(f"{pad}struct htmlk_struct_{declared} "
                                     f"{symbol} = {value};")
                        lines.append(f"{pad}(void){symbol};")
                        continue
                    # Zero every field with an explicit store instead of an
                    # aggregate initializer, so the generated C needs no
                    # -Wmissing-field-initializers exemption.
                    lines.append(f"{pad}struct htmlk_struct_{declared} {symbol};")
                    for field, _typ in definition.fields:
                        lines.append(f"{pad}{symbol}.{struct_member(field)} = 0;")
                    lines.append(f"{pad}(void){symbol};")
                else:
                    detected: list[str] = []
                    value = checked(node.attrs["value"], expected_type=declared,
                                    type_out=detected)
                    typ = detected[0]
                    symbol = bind(name, typ)
                    ctype = c_type(typ)
                    lines.append(f"{pad}{ctype} {symbol} = {value};")
                    # An unused declaration is legal source, not a C -Werror failure.
                    lines.append(f"{pad}(void){symbol};")
            elif tag == "read":
                if target != "linux":  # pragma: no cover - parser gate
                    fail(node, READ_LINUX_ONLY)
                capacity, count_name, eof_name, want_name, truncated_name = \
                    check_read_targets(node, resolve(type_scopes))
                assert capacity is not None
                symbols = resolve(scopes)
                if "arg" in node.attrs:  # pragma: no cover - eof absent by parser gate
                    assert eof_name is None
                    lines.append(
                        f"{pad}{symbols[count_name]} = htmlk_read_arg("
                        f"UINT64_C({node.attrs['arg']}), "
                        f"{symbols[node.attrs['into']]}, UINT64_C({capacity}));")
                else:
                    mode = node.attrs["mode"]
                    if mode not in READ_MODES:  # pragma: no cover - parser gate
                        fail(node, f'<read> mode must be "line", "word" or "bytes" '
                                   f'(got {mode!r})')
                    done_arg = (f"&{symbols[eof_name]}" if eof_name is not None
                                else "NULL")
                    if mode == "bytes":
                        want_arg = (symbols[want_name] if want_name is not None
                                    else f"UINT64_C({capacity})")
                        lines.append(f"{pad}{symbols[count_name]} = htmlk_read_bytes("
                                     f"{symbols[node.attrs['into']]}, "
                                     f"UINT64_C({capacity}), {want_arg}, {done_arg});")
                    elif mode == "line" and truncated_name is not None:
                        lines.append(f"{pad}{symbols[count_name]} = htmlk_read_line_trunc("
                                     f"{symbols[node.attrs['into']]}, "
                                     f"UINT64_C({capacity}), {done_arg}, "
                                     f"&{symbols[truncated_name]});")
                    else:
                        helper = "htmlk_read_line" if mode == "line" else "htmlk_read_word"
                        lines.append(f"{pad}{symbols[count_name]} = {helper}("
                                     f"{symbols[node.attrs['into']]}, "
                                     f"UINT64_C({capacity}), {done_arg});")
            elif tag == "input":
                name = validate_name(node)
                if name in scopes[-1]:
                    fail(node, f"variable {name!r} is already declared in this scope")
                ok_name = check_input_ok(node, resolve(type_scopes))
                ok_symbol = resolve(scopes)[ok_name] if ok_name is not None else None
                typ = node.attrs["type"]
                kind = INPUT_KIND[typ]
                symbol = bind(name, typ)
                ctype = c_type(typ)
                ok_arg = f", &{ok_symbol}" if ok_symbol is not None else ", NULL"
                if "arg" in node.attrs:
                    call = (f"htmlk_input_number_arg(UINT64_C({node.attrs['arg']}), "
                            f"{kind}u{ok_arg})")
                else:
                    call = f"htmlk_input_number_stdin({kind}u{ok_arg})"
                lines.append(f"{pad}{ctype} {symbol} = ({ctype})({call});")
                # An unused declaration is legal source, not a C -Werror failure.
                lines.append(f"{pad}(void){symbol};")
            elif tag == "array":
                name = validate_name(node)
                if name in scopes[-1]:
                    fail(node, f"variable {name!r} is already declared in this scope")
                typ = node.attrs["type"]
                element = element_code(typ)
                size = int(node.attrs["length"])
                symbol = bind(name, array_code(element, size))
                if struct_details(element) is not None:
                    # A struct array is a value array: every element owns its
                    # field slots and starts zero, exactly like a <let> struct.
                    fields = structs[typ].fields
                    zero = f"htmlk_array_init_{binding_id}"
                    lines.append(f"{pad}struct htmlk_struct_{typ} {symbol}[{size}];")
                    # The loop variable lives in the for statement's own scope,
                    # and it is used by the condition, so no (void) is needed.
                    lines.append(f"{pad}for (uint64_t {zero} = 0; "
                                 f"{zero} < UINT64_C({size}); ++{zero}) {{")
                    for field, _field_type in fields:
                        lines.append(f"{pad}  {symbol}[{zero}].{struct_member(field)} = 0;")
                    lines.append(f"{pad}}}")
                    lines.append(f"{pad}(void){symbol};")
                else:
                    static = ("static " if target == "linux" and len(scopes) == 1
                              and size > MAX_ARRAY_LENGTH else "")
                    lines.extend([
                        f"{pad}{static}{c_type(typ)} {symbol}[{size}] = {{0}};",
                        f"{pad}(void){symbol};",
                    ])
            elif tag == "store":
                name = validate_name(node)
                raw_type = resolve(type_scopes).get(name, "")
                capacity = bytes_length(raw_type)
                if capacity is not None:
                    # One byte write: the index is bounds-checked with the same
                    # guard as a read and the value keeps the low 8 bits.
                    ci: list[str] = []
                    cv: list[str] = []
                    ie: list[bool] = []
                    ve: list[bool] = []
                    index_c = checked_index(node.attrs["index"], capacity, "bytes",
                                            called_out=ci, effect_out=ie)
                    value = checked(node.attrs["value"], expected_type="u64",
                                    byte_store=True, called_out=cv, effect_out=ve)
                    symbol = resolve(scopes)[name]
                    if target == "linux" and ie[0] and ve[0]:
                        lines.extend([
                            f"{pad}{{",
                            f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                            f"(uint64_t)({index_c}), UINT64_C({capacity}));",
                            f"{pad}  uint64_t htmlk_seq_1 = {value};",
                            f"{pad}  {symbol}[htmlk_seq_0] = (unsigned char)(htmlk_seq_1);",
                            f"{pad}}}"])
                    else:
                        lines.append(f"{pad}{symbol}[htmlk_checked_index((uint64_t)("
                                     f"{index_c}), UINT64_C({capacity}))] = "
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
                value = checked(node.attrs["value"], expected_type=element, called_out=cv,
                                effect_out=ve)
                symbol = resolve(scopes)[name]
                if target == "linux" and ie[0] and ve[0]:
                    lines.extend([
                        f"{pad}{{",
                        f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                        f"(uint64_t)({index_c}), UINT64_C({length}));",
                        f"{pad}  {c_type(element)} htmlk_seq_1 = {value};",
                        f"{pad}  {symbol}[htmlk_seq_0] = htmlk_seq_1;",
                        f"{pad}}}"])
                else:
                    lines.append(f"{pad}{array_element(symbol, index_c, length)} = {value};")
            elif tag == "set":
                base, index, field = set_target(node)
                symbols = resolve(scopes)
                types = resolve(type_scopes)
                if base not in symbols:
                    fail(node, f"undefined variable {base!r}")
                if bytes_length(types.get(base, "")) is not None:
                    fail(node, bytes_set_error(base))
                if index is not None:
                    detail = array_details(types[base])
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
                    location = array_element(symbols[base], index_c, length)
                    if field is None:
                        # One whole struct array element: a copy of a value of the
                        # same declared struct type, guarded by the same index rule.
                        ve: list[bool] = []
                        value = checked(node.attrs["value"], struct_expected=element,
                                        called_out=cv, effect_out=ve)
                        if target == "linux" and ie[0] and ve[0]:
                            lines.extend([
                                f"{pad}{{",
                                f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                                f"(uint64_t)({index_c}), UINT64_C({length}));",
                                f"{pad}  struct htmlk_struct_{struct_name} htmlk_seq_1 = {value};",
                                f"{pad}  {symbols[base]}[htmlk_seq_0] = htmlk_seq_1;",
                                f"{pad}}}"])
                        else:
                            lines.append(f"{pad}{location} = {value};")
                        continue
                    field_type = struct_target_type(node, structs[struct_name],
                                                    field, f"{base}[index]")
                    if field_type not in SCALAR_TYPES:
                        # A whole nested member: one value written into every
                        # slot under its path, with the index evaluated once.
                        ve = []
                        value = checked(node.attrs["value"],
                                        struct_expected=struct_code(field_type),
                                        called_out=cv, effect_out=ve)
                        if target == "linux" and ie[0] and ve[0]:
                            lines.extend([
                                f"{pad}{{",
                                f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                                f"(uint64_t)({index_c}), UINT64_C({length}));",
                                f"{pad}  struct htmlk_struct_{field_type} htmlk_seq_1 = {value};",
                                f"{pad}  {scatter_name(struct_name, field)}"
                                f"(&({symbols[base]}[htmlk_seq_0]), htmlk_seq_1);",
                                f"{pad}}}"])
                        else:
                            lines.append(f"{pad}{scatter_name(struct_name, field)}"
                                         f"(&({location}), {value});")
                        continue
                    ve = []
                    value = checked(node.attrs["value"], expected_type=field_type,
                                    called_out=cv, effect_out=ve)
                    if target == "linux" and ie[0] and ve[0]:
                        lines.extend([
                            f"{pad}{{",
                            f"{pad}  uint64_t htmlk_seq_0 = htmlk_checked_index("
                            f"(uint64_t)({index_c}), UINT64_C({length}));",
                            f"{pad}  {c_type(field_type)} htmlk_seq_1 = {value};",
                            f"{pad}  {symbols[base]}[htmlk_seq_0]."
                            f"{struct_member(field)} = {struct_store(field_type, 'htmlk_seq_1')};",
                            f"{pad}}}"])
                    else:
                        lines.append(f"{pad}{location}.{struct_member(field)} = "
                                     f"{struct_store(field_type, value)};")
                    continue
                    lines.append(f"{pad}{location}.{struct_member(field)} = "
                                 f"{struct_store(field_type, value)};")
                elif field is None:
                    if array_details(types[base]) is not None:
                        element = array_details(types[base])[0]
                        if struct_details(element) is not None:
                            fail(node, f"array {base!r} holds struct "
                                       f"{struct_details(element)} elements; write one "
                                       f"field with <set name=\"{base}[index].field\">")
                        fail(node, f"array {base!r} requires an indexed element; use <store>")
                    struct_name = struct_details(types[base])
                    if struct_name is not None:
                        value = checked(node.attrs["value"],
                                        struct_expected=types[base])
                        lines.append(f"{pad}{symbols[base]} = {value};")
                        continue
                    value = checked(node.attrs["value"], expected_type=types[base])
                    lines.append(f"{pad}{symbols[base]} = {value};")
                else:
                    struct_name = struct_details(types[base])
                    if struct_name is None:
                        fail(node, f"variable {base!r} is not a struct; field access "
                                   f'needs <let name="{base}" type="StructName"/>')
                    field_type = struct_target_type(node, structs[struct_name],
                                                    field, base)
                    if field_type not in SCALAR_TYPES:
                        # A whole nested member target: scatter one value into
                        # every slot under the path (M2-UX25).
                        value = checked(node.attrs["value"],
                                        struct_expected=struct_code(field_type))
                        lines.append(f"{pad}{scatter_name(struct_name, field)}"
                                     f"(&({symbols[base]}), {value});")
                        continue
                    value = checked(node.attrs["value"], expected_type=field_type)
                    lines.append(f"{pad}{symbols[base]}.{struct_member(field)} = "
                                 f"{struct_store(field_type, value)};")
            elif tag == "if":
                test = checked(node.attrs["test"], boolean=True)
                alternate = (node.children[-1] if node.children and
                             node.children[-1].tag == "else" else None)
                true_body = node.children[:-1] if alternate else node.children
                lines.append(f"{pad}if ({test}) {{")
                before_branch = work_done
                block(true_body, indent + 1, multiplier)
                true_end = work_done
                if alternate is not None:
                    work_done = before_branch
                    lines.append(f"{pad}}} else {{")
                    block(alternate.children, indent + 1, multiplier)
                    work_done = max(true_end, work_done)
                lines.append(f"{pad}}}")
            elif tag == "repeat":
                count = int(node.attrs["times"])
                temp = f"htmlk_loop_{loop_id}"
                loop_id += 1
                # A zero trip count is a constant false condition: writing
                # `temp < UINT64_C(0)` would trip GCC -Werror=type-limits.
                guard = f"{temp} < UINT64_C({count})" if count else "0"
                lines.append(f"{pad}for (uint64_t {temp} = 0;"
                             f" {guard}; ++{temp}) {{")
                index = None
                if node.source_tag == "for":
                    work_done += multiplier * count
                    if target == "kernel" and work_done > MAX_RUNTIME_STEPS:
                        fail(node, "runtime statement budget exceeded")
                    index = (node.attrs["name"], f"UINT64_C({node.attrs['from']}) + {temp}")
                block(node.children, indent + 1, multiplier * count, index)
                lines.append(f"{pad}}}")
            elif tag == "while":
                if "max" in node.attrs:
                    count = int(node.attrs["max"])
                    test = checked(node.attrs["test"], boolean=True, evaluations=count)
                    # Bound guard checks as well as statements, including early exit.
                    work_done += multiplier * count
                    if target == "kernel" and work_done > MAX_RUNTIME_STEPS:
                        fail(node, "runtime statement budget exceeded")
                    temp = f"htmlk_loop_{loop_id}"
                    loop_id += 1
                    guard = (f"{temp} < UINT64_C({count}) && ({test})"
                             if count else "0")
                    lines.append(f"{pad}for (uint64_t {temp} = 0;"
                                 f" {guard}; ++{temp}) {{")
                    block(node.children, indent + 1, multiplier * count)
                else:
                    # Linux <while> without max=: run until the guard is false.
                    test = checked(node.attrs["test"], boolean=True)
                    work_done += multiplier
                    lines.append(f"{pad}while ({test}) {{")
                    block(node.children, indent + 1, multiplier)
                lines.append(f"{pad}}}")
            elif tag == "break":
                lines.append(f"{pad}break;")
            elif tag == "continue":
                lines.append(f"{pad}continue;")
            elif tag == "halt":
                if not needs_dynamic_halt:
                    # Legacy top-level final halt: the tail returns its literal
                    # code unchanged (byte-identical generated C).
                    break
                text = node.attrs.get("code")
                if text is None:
                    value = "UINT64_C(0)"
                elif halt_code_literal(text):
                    value = f"UINT64_C({int(text)})"
                else:
                    value = checked(text, expected_type="u64", halt_code=True)
                lines.append(f"{pad}htmlk_halt((uint64_t)({value}));")
            else:
                fail(node, f"compiler does not implement <{tag}>")
    statements(program)
    if target == "kernel":
        lines += [
        "#ifdef HTMLK_FB_TEST",
        "  extern void htmlk_fb_verify_probe(void);",
        "  htmlk_fb_verify_probe();",
        "#endif",
        "#ifdef HTMLK_QEMU_TEST_EXIT",
        "  /* Only test kernels write deterministic QEMU success port. */",
        '  __asm__ volatile ("outb %0, %1" : : "a"((unsigned char)0x10),',
        '                    "Nd"((unsigned short)0xf4));',
        "#endif",
        '  __asm__ volatile ("cli");',
        '  for (;;) __asm__ volatile ("hlt");',
        ]
    elif target == "linux":
        if needs_dynamic_halt:
            # Every <halt> exits through htmlk_halt; this return only satisfies
            # main's fallthrough path (a program without a top-level <halt>).
            lines += ["  return 0;"]
        else:
            code = (program[-1].attrs.get("code")
                    if program and program[-1].tag == "halt" else None)
            if code is not None:
                lines += [f"  return fflush(stdout) == EOF || ferror(stdout) ? 1 : {int(code)};"]
            else:
                lines += ["  return fflush(stdout) == EOF || ferror(stdout) ? 1 : 0;"]
    else:
        exit_code = int(program[-1].attrs.get("code", "0"))
        lines += [
            f"  htmlk_user_call(UINT64_C(1), UINT64_C({exit_code}));",
            '  __asm__ volatile ("ud2");',
            "  __builtin_unreachable();",
        ]
    lines += ["}", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Compile HTML Kernel source to native kernel or Linux C")
    ap.add_argument("input", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--target", choices=("kernel", "linux", "user"), default="kernel",
                    help="Kernel: privileged I/O; Linux: stdout; user: numeric register syscalls")
    args = ap.parse_args()
    try:
        generated = compile_html(args.input.read_text(encoding="utf-8"),
                                 target=args.target)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(generated, encoding="utf-8")
    except (CompileError, OSError, UnicodeError) as exc:
        ap.error(f"{args.input}: {exc}")
    print(f"Generated {args.out} ({args.target} x86-64 C source)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
