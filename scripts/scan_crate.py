#!/usr/bin/env python3
"""Reject unproved fallbacks, unexpected axiom files, and known dialect gaps."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from strip_dialect import _skip_block_comment, _skip_quoted, _skip_raw_string  # noqa: E402

IGNORED_DIRS = {"target", ".git"}

DIALECT_PATTERNS = (
    (re.compile(r"\bunion\b"), "union types are outside Rattle's dialect"),
    (re.compile(r"\bstatic\s+mut\b"), "static mut is outside Rattle's dialect"),
    (re.compile(r"\binclude_bytes\s*!"), "include_bytes! is outside Rattle's dialect"),
    (re.compile(r"\basm\s*!"), "asm! is outside Rattle's dialect"),
    (re.compile(r"#\s*\[\s*proc_macro"), "procedural macros are outside Rattle's dialect"),
    (re.compile(r"\brepr\s*\((?:[^()]|\([^()]*\))*\bpacked\b"), "repr(packed) is outside Rattle's dialect"),
)

PROVED_FALSE = re.compile(r"\bproved\s*=\s*False\b")
AXIOM_LINE = re.compile(r"^\s*axiom\s+([A-Za-z0-9_.'-]+)", re.MULTILINE)
BUILD_AXIOMS_KEY = re.compile(r"axioms\s*=(?!=)\s*")


def _iter_crate_files(crate: Path) -> list[Path]:
    files: list[Path] = []
    for root, dirs, names in os.walk(crate):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        root_path = Path(root)
        for name in sorted(names):
            path = root_path / name
            if path.is_file():
                files.append(path)
    return files


def _strip_comments_and_strings(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            out.append(" ")
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i = _skip_block_comment(text, i)
            out.append(" ")
            continue
        raw_end = _skip_raw_string(text, i)
        if raw_end is not None:
            i = raw_end
            out.append(" ")
            continue
        if ch in ("'", '"'):
            end = _skip_quoted(text, i)
            if end is not None:
                i = end
                out.append(" ")
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def iter_sources(crate: Path) -> list[Path]:
    return [path for path in _iter_crate_files(crate) if path.suffix in {".rt", ".rs"}]


def scan_dialect(crate: Path) -> list[str]:
    errors: list[str] = []
    for path in iter_sources(crate):
        text = _strip_comments_and_strings(path.read_text(encoding="utf-8"))
        for pattern, message in DIALECT_PATTERNS:
            if pattern.search(text):
                errors.append(f"{path}: {message}")
    return errors


def _strip_starlark_comments(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            quote = text[i : i + 3] if text[i : i + 3] == ch * 3 else ch
            out.append(quote)
            i += len(quote)
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    out.append(text[i : i + 2])
                    i += 2
                    continue
                if text.startswith(quote, i):
                    out.append(quote)
                    i += len(quote)
                    break
                if len(quote) == 1 and text[i] == "\n":
                    out.append("\n")
                    i += 1
                    break
                out.append(text[i])
                i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def scan_unproved(crate: Path) -> list[str]:
    errors: list[str] = []
    for path in _iter_crate_files(crate):
        if path.name in {"BUILD", "BUILD.bazel", "MODULE.bazel"} or path.suffix == ".bzl":
            text = _strip_starlark_comments(path.read_text(encoding="utf-8", errors="replace"))
            if PROVED_FALSE.search(text):
                errors.append(
                    f"{path}: proved = False skips proofs; dual-build requires a proved rattle verdict"
                )
    return errors


def _consume_starlark_string(text: str, i: int) -> tuple[str, int]:
    ch = text[i]
    quote = text[i : i + 3] if text[i : i + 3] == ch * 3 else ch
    i += len(quote)
    chars: list[str] = []
    n = len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n:
            chars.append(text[i : i + 2])
            i += 2
            continue
        if text.startswith(quote, i):
            return ("".join(chars), i + len(quote))
        if len(quote) == 1 and text[i] == "\n":
            return ("".join(chars), i + 1)
        chars.append(text[i])
        i += 1
    return ("".join(chars), n)


def _skip_starlark_balanced(text: str, start: int) -> int:
    pairs = {"[": "]", "(": ")", "{": "}"}
    stack: list[str] = []
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            _, i = _consume_starlark_string(text, i)
            continue
        if ch in pairs:
            stack.append(pairs[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
            if not stack:
                return i + 1
        i += 1
    return n


def _extract_starlark_axiom_strings(block: str) -> set[str]:
    values: set[str] = set()
    i = 0
    n = len(block)
    brace_depth = 0
    while i < n:
        ch = block[i]
        if ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
        elif ch in ('"', "'"):
            value, end = _consume_starlark_string(block, i)
            j = end
            while j < n and block[j].isspace():
                j += 1
            is_dict_key = brace_depth > 0 and j < n and block[j] == ":"
            if value and not is_dict_key:
                values.add(value)
            i = end
            continue
        i += 1
    return values


def _find_starlark_else(text: str, start: int) -> int | None:
    pairs = {"[": "]", "(": ")", "{": "}"}
    stack: list[str] = []
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            _, i = _consume_starlark_string(text, i)
            continue
        if ch in pairs:
            stack.append(pairs[ch])
            i += 1
            continue
        if ch in ")]}":
            if not stack:
                return None
            if ch == stack[-1]:
                stack.pop()
            i += 1
            continue
        if not stack and ch == ",":
            return None
        if not stack and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            if text.startswith("else", i) and (
                i + 4 >= n or not (text[i + 4].isalnum() or text[i + 4] == "_")
            ):
                return i + 4
        i += 1
    return None


def _extract_build_axioms(text: str) -> set[str]:
    names: set[str] = set()
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            _, i = _consume_starlark_string(text, i)
            continue
        if ch == "a" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            match = BUILD_AXIOMS_KEY.match(text, i)
            if match is not None:
                j = match.end()
                while j < n:
                    while j < n and text[j].isspace():
                        j += 1
                    if j >= n:
                        break
                    if text[j] in "([{":
                        end = _skip_starlark_balanced(text, j)
                        names.update(_extract_starlark_axiom_strings(text[j:end]))
                        j = end
                    elif text[j] in ('"', "'"):
                        value, j = _consume_starlark_string(text, j)
                        if value:
                            names.add(value)
                    elif text[j].isdigit():
                        while j < n and text[j].isalnum():
                            j += 1
                    elif text[j].isalpha() or text[j] == "_":
                        while j < n and (text[j].isalnum() or text[j] in "_."):
                            j += 1
                    else:
                        break
                    # Consume postfix subscript, call, and attribute chains.
                    while j < n:
                        while j < n and text[j].isspace():
                            j += 1
                        if j < n and text[j] == "[":
                            j = _skip_starlark_balanced(text, j)
                        elif j < n and text[j] == "(":
                            end = _skip_starlark_balanced(text, j)
                            names.update(_extract_starlark_axiom_strings(text[j:end]))
                            j = end
                        elif j < n and text[j] == ".":
                            j += 1
                            while j < n and text[j].isspace():
                                j += 1
                            if j < n and (text[j].isalpha() or text[j] == "_"):
                                while j < n and (text[j].isalnum() or text[j] == "_"):
                                    j += 1
                            else:
                                break
                        else:
                            break
                    if j < n and text[j] in "+*":
                        j += 1
                        continue
                    if (
                        text.startswith("if", j)
                        and (j + 2 >= n or not (text[j + 2].isalnum() or text[j + 2] == "_"))
                    ):
                        else_end = _find_starlark_else(text, j + 2)
                        if else_end is not None:
                            j = else_end
                            continue
                    break
                i = j
                continue
        i += 1
    return names


def declared_axioms(crate: Path) -> set[str]:
    names: set[str] = set()
    for path in _iter_crate_files(crate):
        if path.suffix == ".axioms" or path.name.endswith(".axioms"):
            text = path.read_text(encoding="utf-8", errors="replace")
            names.update(AXIOM_LINE.findall(text))
            if not AXIOM_LINE.search(text) and text.strip():
                names.add(path.name)
        if path.name in {"BUILD", "BUILD.bazel"} or path.suffix == ".bzl":
            text = _strip_starlark_comments(path.read_text(encoding="utf-8", errors="replace"))
            names.update(_extract_build_axioms(text))
    return names


def parse_axiom_file(path: Path) -> list[str]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    return AXIOM_LINE.findall(text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("crate", type=Path)
    parser.add_argument("--allow-axiom", action="append", default=[])
    args = parser.parse_args()
    crate = args.crate.resolve()
    errors = scan_dialect(crate) + scan_unproved(crate)
    allowed = set(args.allow_axiom)
    unexpected = sorted(declared_axioms(crate) - allowed)
    for name in unexpected:
        errors.append(f"{crate}: unexpected axiom {name}")
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
