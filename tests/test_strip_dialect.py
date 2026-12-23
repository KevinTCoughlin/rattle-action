import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from strip_dialect import strip_source  # noqa: E402


class StripDialectTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
