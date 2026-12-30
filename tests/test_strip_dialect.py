import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from strip_dialect import strip_source  # noqa: E402


class StripDialectTests(unittest.TestCase):
    def test_preserves_ghost_followed_by_combining_mark(self) -> None:
        src = "struct S { ghost\u0301: usize, keep: usize }\n"
        self.assertEqual(strip_source(src), src)

    def test_preserves_raw_ghost_identifier(self) -> None:
        src = "struct S { r#ghost: usize, keep: usize }\n"
        self.assertEqual(strip_source(src), src)

    def test_ignores_bracket_in_attribute_comment(self) -> None:
        src = "#[total /* [ */]\nfn keep() {}\n"
        self.assertEqual(strip_source(src), "fn keep() {}\n")

    def test_strips_contracts_and_dialect(self) -> None:
        src = """
#![dialect(Rust)]

#[total]
fn low7(byte: u8) -> u8
    ensures { result < 128 }
{
    byte & 0x7f
}

fn encode(out: &mut [u8]) -> usize
    requires { 5 ≤ length out.old }
{
    0
}
"""
        stripped = strip_source(src)
        self.assertNotIn("dialect", stripped)
        self.assertNotIn("requires", stripped)
        self.assertNotIn("ensures", stripped)
        self.assertNotIn("#[total]", stripped)
        self.assertIn("byte & 0x7f", stripped)
        self.assertIn("fn encode", stripped)

    def test_strips_ghost_and_prove(self) -> None:
        src = """
struct Half {
    value: usize,
    ghost can_double: { 2 * value < 2 ^ usize_bits },
}

fn add(a: usize, b: usize) -> usize {
    let sum = a + b;
    prove! { sum < 256 };
    sum
}
"""
        stripped = strip_source(src)
        self.assertNotIn("ghost", stripped)
        self.assertNotIn("prove!", stripped)
        self.assertIn("value: usize", stripped)
        self.assertIn("sum", stripped)

    def test_ignores_block_comment_braces_in_contracts(self) -> None:
        for comment in ("/* } */", "/* /* nested */ { */"):
            with self.subTest(comment=comment):
                src = "fn f() requires { " + comment + " true } {}"
                self.assertEqual(strip_source(src).split(), ["fn", "f()", "{}"])

    def test_ignores_block_comment_braces_in_ghost_fields(self) -> None:
        src = "struct S { ghost proof: { /* { */ true }, value: usize, }"
        self.assertEqual(strip_source(src).split(), ["struct", "S", "{", "value:", "usize,", "}"])

    def test_keeps_strings(self) -> None:
        src = 'fn main() { println!("requires { not a clause }"); }\n'
        self.assertIn('requires { not a clause }', strip_source(src))

    def test_keeps_whitespace_in_multiline_strings(self) -> None:
        for literal in ('"a  \nb"', 'r#"a\n\n\n\nb"#'):
            with self.subTest(literal=literal):
                src = f'fn main() {{ print!({literal}); }}\n'
                self.assertEqual(strip_source("#![dialect(Rust)]\n" + src), src)

    def test_keeps_raw_strings_and_strips_surrounding_contracts(self) -> None:
        src = r'''
fn raw_backslash() -> &'static str {
    r"\"
}

fn after_raw(x: u8) -> u8
    requires { x < 10 }
{
    x
}

fn raw_hashes() -> &'static str {
    r#"quote " requires { keep me } " end"#
}

fn raw_in_contract(s: &str) -> bool
    requires { s != r#"}"# && s != r"\" && s.as_bytes() != br#"}"# && c_str_ok(cr#"}"#) }
{
    !s.is_empty()
}
'''
        stripped = strip_source(src)
        self.assertIn(r'r"\"', stripped)
        self.assertIn(r'r#"quote " requires { keep me } " end"#', stripped)
        self.assertNotIn("requires { x < 10 }", stripped)
        self.assertNotIn('s != r#"}"#', stripped)
        self.assertIn("!s.is_empty()", stripped)

    def test_strips_contracts_around_lifetimes_and_char_literals(self) -> None:
        src = """
fn borrow<'a>(x: &'a u8) -> &'a u8
    requires { *x < 10 }
{
    x
}

fn check(s: &'static str, c: char) -> bool
    ensures { let _: &'static str = s; c != '}' && c != '\\'' }
{
    c != '}' && c != '\\'' && !s.is_empty()
}

struct Ref<'a> {
    ghost tag: &'a str,
    inner: &'a u8,
}
"""
        stripped = strip_source(src)
        self.assertNotIn("requires", stripped)
        self.assertNotIn("ensures", stripped)
        self.assertNotIn("ghost", stripped)
        self.assertIn("fn borrow<'a>(x: &'a u8) -> &'a u8", stripped)
        self.assertIn("c != '}' && c != '\\'' && !s.is_empty()", stripped)
        self.assertIn("inner: &'a u8,", stripped)

    def test_strips_ghost_with_comments(self) -> None:
        src = """
struct Guarded {
    ghost inv_block: { /* { not a real brace */ x < 10 },
    ghost inv_comma: /* a, b */ { y < 20 },
    ghost inv_line: { // comment with { and ,
        z < 30
    },
    value: usize,
}
"""
        stripped = strip_source(src)
        self.assertNotIn("ghost", stripped)
        self.assertNotIn("inv_block", stripped)
        self.assertNotIn("inv_comma", stripped)
        self.assertNotIn("inv_line", stripped)
        self.assertIn("value: usize,", stripped)
        self.assertIn("struct Guarded {", stripped)

    def test_strips_prove_with_parens_and_brackets(self) -> None:
        src = """
fn f(a: usize, b: usize) -> usize {
    prove!(a + b < 256);
    prove![a <= b];
    a + b
}
"""
        stripped = strip_source(src)
        self.assertNotIn("prove!", stripped)
        self.assertNotIn("256", stripped)
        self.assertNotIn("<=", stripped)
        self.assertIn("a + b", stripped)

    def test_strips_ghost_with_function_pointer_in_generic(self) -> None:
        src = "struct S { ghost cb: Result<fn() -> u8, E>, keep: usize }"
        self.assertEqual(strip_source(src).split(), "struct S { keep: usize }".split())

    def test_strips_ghost_with_brackets_generics_and_inline_struct_close(self) -> None:
        src = """
struct Complex {
    ghost arr: [u8; 4],
    ghost pair: Result<u8, u16>,
    value: usize,
}

struct Inline { value: usize, ghost inv: { value < 10 } }

fn after() -> usize { 1 }
"""
        stripped = strip_source(src)
        self.assertNotIn("ghost", stripped)
        self.assertNotIn("4],", stripped)
        self.assertNotIn("u16>,", stripped)
        self.assertIn("struct Complex {", stripped)
        self.assertIn("value: usize,", stripped)
        self.assertIn("struct Inline { value: usize, }", stripped)
        self.assertIn("fn after() -> usize { 1 }", stripped)

    def test_strips_trailing_ghost_param_and_tuple_field(self) -> None:
        fn_src = "fn f(x: u8, ghost p: { x < 10 }) -> u8 { x }\n"
        self.assertEqual(strip_source(fn_src), "fn f(x: u8, ) -> u8 { x }\n")

        tuple_src = "struct S(u8, ghost p: { true });\nfn main() {}\n"
        self.assertEqual(strip_source(tuple_src), "struct S(u8, );\nfn main() {}\n")

        enum_src = "enum E { A(u8, ghost p: { true }), B }\n"
        self.assertEqual(strip_source(enum_src), "enum E { A(u8, ), B }\n")

    def test_strips_whitespace_and_comments_matching_rustc_needs_strip(self) -> None:
        self.assertEqual(
            strip_source("fn main() { prove ! { 1 < 2 }; }\n"),
            "fn main() {  }\n",
        )
        self.assertEqual(
            strip_source("fn main() { prove! /* note */ (1 < 2); }\n"),
            "fn main() {  }\n",
        )
        self.assertEqual(
            strip_source("#[ /* note */ total ]\nfn main() {}\n"),
            "fn main() {}\n",
        )
        self.assertEqual(
            strip_source("fn f() requires /* note */ { true } {}\n"),
            "fn f()  {}\n",
        )
        self.assertEqual(
            strip_source("fn main() { let prove = 1; let _ = prove; }\n"),
            "fn main() { let prove = 1; let _ = prove; }\n",
        )


if __name__ == "__main__":
    unittest.main()
