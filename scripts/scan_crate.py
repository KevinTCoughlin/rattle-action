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
    (re.compile(r"repr\s*\(\s*packed"), "repr(packed) is outside Rattle's dialect"),
)

PROVED_FALSE = re.compile(r"proved\s*=\s*False")
AXIOM_LINE = re.compile(r"^\s*axiom\s+([A-Za-z0-9_.'-]+)", re.MULTILINE)
BUILD_AXIOMS = re.compile(r"axioms\s*=\s*(?:\[(.*?)\]|\((.*?)\))", re.DOTALL)
STRING = re.compile(r'"([^"]+)"|\'([^\']+)\'')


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


def scan_unproved(crate: Path) -> list[str]:
    errors: list[str] = []
    for path in _iter_crate_files(crate):
        if path.name in {"BUILD", "BUILD.bazel", "MODULE.bazel"} or path.suffix == ".bzl":
            text = path.read_text(encoding="utf-8", errors="replace")
            if PROVED_FALSE.search(text):
                errors.append(
                    f"{path}: proved = False skips proofs; dual-build requires a proved rattle verdict"
                )
    return errors


def declared_axioms(crate: Path) -> set[str]:
    names: set[str] = set()
    for path in _iter_crate_files(crate):
        if path.suffix == ".axioms" or path.name.endswith(".axioms"):
            text = path.read_text(encoding="utf-8", errors="replace")
            names.update(AXIOM_LINE.findall(text))
            if not AXIOM_LINE.search(text) and text.strip():
                names.add(path.name)
        if path.name in {"BUILD", "BUILD.bazel"} or path.suffix == ".bzl":
            text = path.read_text(encoding="utf-8", errors="replace")
            for list_block, tuple_block in BUILD_AXIOMS.findall(text):
                block = list_block or tuple_block
                for dq, sq in STRING.findall(block):
                    names.add(dq or sq)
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
