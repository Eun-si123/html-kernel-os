#!/usr/bin/env python3
"""A small GBNF parser and matcher, used to check a grammar against real programs.

Why this exists: grammar-constrained decoding is only useful if the grammar
accepts the language it is supposed to constrain. `llama.cpp` ships no
stand-alone validator in the CPU release archive, so this module parses the
subset of GBNF that `scripts/build_htmlk_gbnf.py` emits (rules, alternation,
groups, string literals, character classes, `*`, `+`, `?`) and answers one
question with an Earley parser: is this exact text in the grammar's language?

It is an oracle, not a decoder. It never touches a model, and it makes no claim
about what a model will produce; it only proves that a given program is inside
(or outside) the grammar the decoder was given.

    python3 scripts/gbnf_match.py agent-evals/comparison/htmlk.gbnf --accept FILE...
    echo '<program><main><halt/></main></program>' | python3 scripts/gbnf_match.py \\
        agent-evals/comparison/htmlk.gbnf --rule document --accept -   # exit 0 or 1
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import sys

EPSILON = ()
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'", "0": "\0"}


class GrammarError(ValueError):
    """The grammar text is not in the supported GBNF subset."""


@dataclass(frozen=True)
class Literal:
    text: str


@dataclass(frozen=True)
class CharClass:
    negated: bool
    ranges: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Ref:
    name: str


def _unescape(text: str, index: int) -> tuple[str, int]:
    """Read one escape sequence starting after the backslash."""
    if index >= len(text):
        raise GrammarError("trailing backslash")
    char = text[index]
    if char == "x":
        value = int(text[index + 1:index + 3], 16)
        return chr(value), index + 3
    if char == "u":
        value = int(text[index + 1:index + 5], 16)
        return chr(value), index + 5
    if char in _ESCAPES:
        return _ESCAPES[char], index + 1
    raise GrammarError(f"unsupported escape \\{char}")


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.index = 0

    def parse(self) -> dict[str, list]:
        rules: dict[str, list] = {}
        while True:
            self._skip()
            if self.index >= len(self.text):
                return rules
            name = self._name()
            self._skip()
            if not self.text.startswith("::=", self.index):
                raise GrammarError(f"expected ::= after {name} at {self.index}")
            self.index += 3
            rules[name] = self._alternation()
            if name in rules and rules[name] is None:
                raise GrammarError(f"empty rule {name}")

    def _skip(self) -> None:
        while self.index < len(self.text):
            char = self.text[self.index]
            if char in " \t\r\n":
                self.index += 1
            elif char == "#":
                while self.index < len(self.text) and self.text[self.index] != "\n":
                    self.index += 1
            else:
                return

    def _name(self) -> str:
        start = self.index
        while self.index < len(self.text) and (self.text[self.index].isalnum()
                                               or self.text[self.index] in "-_"):
            self.index += 1
        if start == self.index:
            raise GrammarError(f"expected a rule name at {self.index}")
        return self.text[start:self.index]

    def _alternation(self) -> list:
        branches = [self._sequence()]
        while True:
            self._skip()
            if self.index < len(self.text) and self.text[self.index] == "|":
                self.index += 1
                branches.append(self._sequence())
            else:
                return branches

    def _sequence(self) -> list:
        items = []
        while True:
            self._skip()
            if self.index >= len(self.text) or self.text[self.index] in "|)":
                return items
            if items and self._at_rule_start():
                return items
            atom = self._atom()
            items.append(self._postfix(atom))

    def _at_rule_start(self) -> bool:
        """A newline followed by `name ::=` ends the current alternative."""
        index = self.index
        while index < len(self.text) and self.text[index] in " \t\r\n":
            index += 1
        start = index
        while index < len(self.text) and (self.text[index].isalnum()
                                          or self.text[index] in "-_"):
            index += 1
        if start == index:
            return False
        while index < len(self.text) and self.text[index] in " \t":
            index += 1
        return self.text.startswith("::=", index)

    def _postfix(self, atom):
        while self.index < len(self.text) and self.text[self.index] in "*+?":
            atom = (self.text[self.index], atom)
            self.index += 1
        return atom

    def _atom(self):
        char = self.text[self.index]
        if char == '"':
            self.index += 1
            out = []
            while True:
                if self.index >= len(self.text):
                    raise GrammarError("unterminated string literal")
                current = self.text[self.index]
                if current == '"':
                    self.index += 1
                    return Literal("".join(out))
                if current == "\\":
                    piece, self.index = _unescape(self.text, self.index + 1)
                    out.append(piece)
                else:
                    out.append(current)
                    self.index += 1
        if char == "[":
            return self._charclass()
        if char == "(":
            self.index += 1
            branches = self._alternation()
            self._skip()
            if self.index >= len(self.text) or self.text[self.index] != ")":
                raise GrammarError("unbalanced group")
            self.index += 1
            return ("group", branches)
        if char.isalnum() or char == "_":
            return Ref(self._name())
        raise GrammarError(f"unsupported grammar syntax at {self.index}: {char!r}")

    def _charclass(self) -> CharClass:
        self.index += 1
        negated = False
        if self.index < len(self.text) and self.text[self.index] == "^":
            negated = True
            self.index += 1
        ranges: list[tuple[str, str]] = []
        while True:
            if self.index >= len(self.text):
                raise GrammarError("unterminated character class")
            char = self.text[self.index]
            if char == "]":
                self.index += 1
                return CharClass(negated, tuple(ranges))
            if char == "\\":
                low, self.index = _unescape(self.text, self.index + 1)
            else:
                low, self.index = char, self.index + 1
            if self.index + 1 < len(self.text) and self.text[self.index] == "-" \
                    and self.text[self.index + 1] != "]":
                self.index += 1
                high = self.text[self.index]
                if high == "\\":
                    high, self.index = _unescape(self.text, self.index + 1)
                else:
                    self.index += 1
                ranges.append((low, high))
            else:
                ranges.append((low, low))


class Grammar:
    """A GBNF grammar compiled to plain BNF productions for the Earley parser."""

    def __init__(self, text: str, root: str | None = None) -> None:
        rules = _Parser(text).parse()
        if not rules:
            raise GrammarError("empty grammar")
        self.counter = 0
        self.rules: dict[str, list[tuple]] = {}
        for name, branches in rules.items():
            self.rules[name] = [self._sequence(branch) for branch in branches]
        self.root = root or next(iter(rules))
        if self.root not in self.rules:
            raise GrammarError(f"unknown root rule {self.root!r}")

    def _fresh(self) -> str:
        self.counter += 1
        return f"__g{self.counter}"

    def _sequence(self, items: list) -> tuple:
        symbols: list = []
        for item in items:
            if isinstance(item, tuple) and len(item) == 2 and item[0] in "*+?":
                operator, inner = item
                name = self._fresh()
                body = self._symbol(inner)
                if operator == "*":
                    self.rules[name] = [EPSILON, (body, name)]
                elif operator == "+":
                    self.rules[name] = [(body,), (body, name)]
                else:
                    self.rules[name] = [EPSILON, (body,)]
                symbols.append(name)
            else:
                symbols.append(self._symbol(item))
        return tuple(symbols)

    def _symbol(self, item):
        if isinstance(item, Literal):
            symbols = tuple(("c", char) for char in item.text)
            if len(symbols) == 1:
                return symbols[0]
            name = self._fresh()
            self.rules[name] = [symbols]
            return name
        if isinstance(item, CharClass):
            return ("class", item.negated, item.ranges)
        if isinstance(item, Ref):
            return item.name
        if isinstance(item, tuple) and item[0] == "group":
            name = self._fresh()
            self.rules[name] = [self._sequence(branch) for branch in item[1]]
            return name
        raise GrammarError(f"unsupported symbol {item!r}")

    def accepts(self, text: str, root: str | None = None) -> bool:
        """True when `text` is a complete sentence of the grammar."""
        complete, _items = self._run(text, root or self.root)
        return complete

    def accepts_prefix(self, text: str, root: str | None = None) -> bool:
        """True when `text` can still be extended into a sentence.

        A decoder cut off by a token budget leaves exactly this: a prefix of the
        language, never a broken sentence. A complete sentence is also a prefix,
        so `accepts` implies this.
        """
        _complete, items = self._run(text, root or self.root)
        return items > 0

    def _run(self, text: str, start: str) -> tuple[bool, int]:
        if start not in self.rules:
            raise GrammarError(f"unknown rule {start!r}")
        if start not in self.rules:
            raise GrammarError(f"unknown rule {start!r}")
        # Flatten every production into one table so an Earley item is
        # (production id, dot position, origin position).
        productions: list[tuple] = []
        names: list[str] = []
        by_name: dict[str, list[int]] = {}
        for name, branches in self.rules.items():
            for branch in branches:
                by_name.setdefault(name, []).append(len(productions))
                productions.append(branch)
                names.append(name)
        entry = len(productions)
        productions.append((start,))
        names.append("@@root")
        chart: list[set[tuple[int, int, int]]] = [set() for _ in range(len(text) + 1)]
        # expect[position][nonterminal] lists the items at that position that
        # are waiting for that nonterminal, so completion never scans a whole
        # chart set (the difference between minutes and seconds on a 400-line
        # program).
        expect: list[dict[str, list[tuple[int, int, int]]]] = [dict() for _ in range(len(text) + 1)]

        def add(position: int, item: tuple[int, int, int]) -> bool:
            if item in chart[position]:
                return False
            chart[position].add(item)
            pid, dot, _origin = item
            production = productions[pid]
            if dot < len(production) and isinstance(production[dot], str):
                expect[position].setdefault(production[dot], []).append(item)
            return True

        add(0, (entry, 0, 0))
        for position in range(len(text) + 1):
            # Closure to a fixpoint: a parent item can appear after the
            # nonterminal it expects was already recognised at this position
            # (a nullable child), so one agenda pass is not enough.
            while True:
                before = len(chart[position])
                agenda = [item for pos_items in (chart[position],) for item in pos_items]
                processed: set[tuple[int, int, int]] = set()
                while agenda:
                    item = agenda.pop()
                    if item in processed:
                        continue
                    processed.add(item)
                    pid, dot, origin = item
                    production = productions[pid]
                    if dot < len(production):
                        symbol = production[dot]
                        if isinstance(symbol, str):
                            for other in by_name.get(symbol, ()):
                                candidate = (other, 0, position)
                                if candidate not in chart[position] and add(position, candidate):
                                    agenda.append(candidate)
                        elif position < len(text) and self._match(symbol, text[position]):
                            candidate = (pid, dot + 1, origin)
                            if candidate not in chart[position + 1]:
                                add(position + 1, candidate)
                    else:
                        for parent_id, parent_dot, parent_origin in expect[origin].get(names[pid], ()):
                            candidate = (parent_id, parent_dot + 1, parent_origin)
                            if candidate not in chart[position] and add(position, candidate):
                                agenda.append(candidate)
                if len(chart[position]) == before:
                    break
        return (entry, 1, 0) in chart[len(text)], len(chart[len(text)])

    @staticmethod
    def _match(symbol, char: str) -> bool:
        if symbol[0] == "c":
            return symbol[1] == char
        negated, ranges = symbol[1], symbol[2]
        inside = any(low <= char <= high for low, high in ranges)
        return inside != negated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("grammar", type=Path)
    parser.add_argument("--rule", help="start rule (default: the grammar's first rule)")
    parser.add_argument("--accept", action="append", default=[],
                        help="file whose exact text must be accepted ('-' reads stdin)")
    parser.add_argument("--reject", action="append", default=[],
                        help="file whose exact text must be rejected")
    args = parser.parse_args()
    grammar = Grammar(args.grammar.read_text(encoding="utf-8"), args.rule)
    failures = 0
    for path in args.accept:
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        ok = grammar.accepts(text)
        print(("ACCEPT " if ok else "MISS   ") + path)
        failures += 0 if ok else 1
    for path in args.reject:
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        ok = grammar.accepts(text)
        print(("UNEXPECTED " if ok else "REJECT ") + path)
        failures += 1 if ok else 0
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
