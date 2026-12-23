#!/usr/bin/env python3
"""Reject unproved fallbacks, unexpected axiom files, and known dialect gaps."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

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


def iter_sources(crate: Path) -> list[Path]:
    files: list[Path] = []
    for path in crate.rglob("*"):
        if path.is_file() and path.suffix in {".rt", ".rs"}:
            files.append(path)
    return files


def scan_dialect(crate: Path) -> list[str]:
    errors: list[str] = []
    for path in iter_sources(crate):
        text = path.read_text(encoding="utf-8")
        for pattern, message in DIALECT_PATTERNS:
            if pattern.search(text):
                errors.append(f"{path}: {message}")
    return errors


def scan_unproved(crate: Path) -> list[str]:
    errors: list[str] = []
    for path in crate.rglob("*"):
        if not path.is_file():
            continue
        if path.name in {"BUILD", "BUILD.bazel", "MODULE.bazel"} or path.suffix == ".bzl":
            text = path.read_text(encoding="utf-8", errors="replace")
            if PROVED_FALSE.search(text):
                errors.append(
                    f"{path}: proved = False skips proofs; dual-build requires a proved rattle verdict"
                )
    return errors


def declared_axioms(crate: Path) -> set[str]:
    names: set[str] = set()
    for path in crate.rglob("*"):
        if not path.is_file():
            continue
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
