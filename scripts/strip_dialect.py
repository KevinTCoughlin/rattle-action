#!/usr/bin/env python3
"""Strip Rattle-only syntax so rustc can compile the same dialect source."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ATTRS = (
    "dialect",
    "total",
    "never_panics",
    "unconfined",
    "partial",
)
CLAUSES = ("requires", "ensures")


def _is_ident_char(ch: str) -> bool:
    # A valid prefix lets isidentifier check XID_Continue, including combining marks.
    return ("a" + ch).isidentifier()


def strip_source(text: str) -> str:
    out: list[str] = []
    i = 0
    n = len(text)

    def peek(offset: int = 0) -> str:
        j = i + offset
        return text[j] if 0 <= j < n else ""

    while i < n:
        ch = text[i]

        if ch == "/" and peek(1) == "/":
            while i < n and text[i] != "\n":
                out.append(text[i])
                i += 1
            continue

        if ch == "/" and peek(1) == "*":
            end = _skip_block_comment(text, i)
            out.append(text[i:end])
            i = end
            continue

        raw_end = _skip_raw_string(text, i)
        if raw_end is not None:
            out.append(text[i:raw_end])
            i = raw_end
            continue

        if ch in ("'", '"'):
            end = _skip_quoted(text, i)
            if end is not None:
                out.append(text[i:end])
                i = end
                continue
            out.append(ch)
            i += 1
            continue

        if text.startswith("#!", i) or text.startswith("#[", i):
            j = i + 1
            if j < n and text[j] == "!":
                j += 1
            if j < n and text[j] == "[":
                j += 1
            j = _skip_ws_and_comments(text, j)
            name_start = j
            while j < n and _is_ident_char(text[j]):
                j += 1
            name = text[name_start:j]
            if name in ATTRS:
                i = _skip_balanced(text, i, "[", "]")
                if i < n and text[i] == "\n" and (not out or out[-1] == "\n"):
                    i += 1
                continue

        if _starts_keyword(text, i, "prove"):
            bang = _skip_ws_and_comments(text, i + len("prove"))
            if bang < n and text[bang] == "!":
                i = _skip_prove(text, bang + 1)
                continue

        if _starts_keyword(text, i, "ghost"):
            i = _skip_ghost(text, i)
            continue

        skipped_clause = False
        for clause in CLAUSES:
            if _starts_keyword(text, i, clause):
                j = _skip_ws_and_comments(text, i + len(clause))
                if j < n and text[j] == "{":
                    i = _skip_braces(text, j)
                    skipped_clause = True
                    break
        if skipped_clause:
            continue

        out.append(ch)
        i += 1

    # Whitespace inside multiline literals is part of the program.
    return "".join(out).strip() + "\n"


def _starts_keyword(text: str, i: int, word: str) -> bool:
    if not text.startswith(word, i):
        return False
    # Rust raw identifiers such as r#ghost are ordinary names.
    if i >= 2 and text[i - 2:i] == "r#" and (i == 2 or not _is_ident_char(text[i - 3])):
        return False
    before = text[i - 1] if i else ""
    after = text[i + len(word)] if i + len(word) < len(text) else ""
    if before and _is_ident_char(before):
        return False
    if after and _is_ident_char(after):
        return False
    return True


def _skip_block_comment(text: str, i: int) -> int:
    depth = 1
    i += 2
    while i < len(text) and depth:
        if text.startswith("/*", i):
            depth += 1
            i += 2
        elif text.startswith("*/", i):
            depth -= 1
            i += 2
        else:
            i += 1
    return i


def _skip_raw_string(text: str, i: int) -> int | None:
    n = len(text)
    if i > 0 and _is_ident_char(text[i - 1]):
        return None
    if text[i] == "r":
        j = i + 1
    elif text[i] in ("b", "c") and i + 1 < n and text[i + 1] == "r":
        j = i + 2
    else:
        return None
    hashes = 0
    while j < n and text[j] == "#":
        hashes += 1
        j += 1
    if j >= n or text[j] != '"':
        return None
    closing = '"' + "#" * hashes
    close_idx = text.find(closing, j + 1)
    if close_idx == -1:
        return n
    return close_idx + len(closing)


def _skip_quoted(text: str, i: int) -> int | None:
    n = len(text)
    ch = text[i]
    if ch == '"':
        i += 1
        while i < n:
            if text[i] == "\\":
                i += 2
                continue
            if text[i] == '"':
                return i + 1
            i += 1
        return n
    if ch == "'":
        # Match Rust char literals ('a', '\n', '\'', '\x7f', '\u{1234}') without
        # treating lifetimes/labels ('a, 'static, '_) as unclosed quotes.
        if i + 2 < n and text[i + 1] not in ("\\", "'", "\n") and text[i + 2] == "'":
            return i + 3
        if i + 1 < n and text[i + 1] == "\\":
            j = i + 1
            while j < n and text[j] not in ("\n", " ", "\t"):
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "'":
                    return j + 1
                j += 1
    return None


def _skip_balanced(text: str, i: int, open_ch: str = "{", close_ch: str = "}") -> int:
    depth = 0
    n = len(text)
    while i < n:
        ch = text[i]
        raw_end = _skip_raw_string(text, i)
        if raw_end is not None:
            i = raw_end
            continue
        if ch in ("'", '"'):
            end = _skip_quoted(text, i)
            if end is not None:
                i = end
                continue
            i += 1
            continue
        if text.startswith("/*", i):
            i = _skip_block_comment(text, i)
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _skip_braces(text: str, i: int) -> int:
    return _skip_balanced(text, i, "{", "}")


def _skip_ws_and_comments(text: str, i: int) -> int:
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i = _skip_block_comment(text, i)
            continue
        break
    return i


def _skip_prove(text: str, i: int) -> int:
    n = len(text)
    i = _skip_ws_and_comments(text, i)
    delims = {"{": "}", "(": ")", "[": "]"}
    if i < n and text[i] in delims:
        i = _skip_balanced(text, i, text[i], delims[text[i]])
    while i < n and text[i] in " \t":
        i += 1
    if i < n and text[i] == ";":
        i += 1
    return i


def _skip_ghost(text: str, i: int) -> int:
    n = len(text)
    i += len("ghost")
    depth_brace = 0
    depth_paren = 0
    depth_bracket = 0
    depth_angle = 0
    while i < n:
        ch = text[i]
        raw_end = _skip_raw_string(text, i)
        if raw_end is not None:
            i = raw_end
            continue
        if ch in ("'", '"'):
            end = _skip_quoted(text, i)
            if end is not None:
                i = end
                continue
            i += 1
            continue
        if text.startswith("/*", i):
            i = _skip_block_comment(text, i)
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "{":
            depth_brace += 1
        elif ch == "}":
            if depth_brace == 0 and depth_paren == 0 and depth_bracket == 0:
                return i
            depth_brace = max(0, depth_brace - 1)
        elif ch == "(":
            depth_paren += 1
        elif ch == ")":
            if depth_brace == 0 and depth_paren == 0 and depth_bracket == 0:
                return i
            depth_paren = max(0, depth_paren - 1)
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]":
            depth_bracket = max(0, depth_bracket - 1)
        elif ch == "<" and depth_brace == 0:
            depth_angle += 1
        elif ch == ">" and depth_brace == 0 and text[i - 1] != "-":
            depth_angle = max(0, depth_angle - 1)
        elif (
            ch in ",;"
            and depth_brace == 0
            and depth_paren == 0
            and depth_bracket == 0
            and depth_angle == 0
        ):
            return i + 1
        elif (
            ch == "\n"
            and depth_brace == 0
            and depth_paren == 0
            and depth_bracket == 0
            and depth_angle == 0
        ):
            # ghost import or field may end at newline after a closing brace
            rest = text[i + 1 :].lstrip()
            if rest.startswith(("fn ", "pub ", "struct ", "enum ", "impl ", "trait ", "mod ", "use ", "}")):
                return i
        i += 1
    return n


def strip_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if path.is_dir():
            (dst / rel).mkdir(parents=True, exist_ok=True)
            continue
        if path.suffix in {".rt", ".rs"}:
            target = dst / rel.with_suffix(".rs")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(strip_source(path.read_text(encoding="utf-8")), encoding="utf-8")
        else:
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    stripped = strip_source(args.input.read_text(encoding="utf-8"))
    if args.output:
        args.output.write_text(stripped, encoding="utf-8")
    else:
        sys.stdout.write(stripped)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
