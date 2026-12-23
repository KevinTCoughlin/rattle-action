import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from scan_crate import declared_axioms, scan_dialect, scan_unproved  # noqa: E402


class ScanCrateTests(unittest.TestCase):
    def test_dialect_fixture(self) -> None:
        errors = scan_dialect(ROOT / "fixtures" / "dialect-violation")
        self.assertTrue(any("union" in error for error in errors))

    def test_unproved_fixture(self) -> None:
        errors = scan_unproved(ROOT / "fixtures" / "unproved-fallback")
        self.assertTrue(any("proved = False" in error for error in errors))

    def test_example_is_clean(self) -> None:
        crate = ROOT / "examples" / "int-codec"
        self.assertEqual(scan_dialect(crate), [])
        self.assertEqual(scan_unproved(crate), [])
        self.assertEqual(declared_axioms(crate), set())

    def test_declared_axioms_supports_single_quoted_and_tuple_build_axioms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            crate = Path(td)
            (crate / "BUILD.bazel").write_text(
                'rattle_binary(\n'
                '    name = "app",\n'
                "    axioms = ['single.ax', \"double.ax\"],\n"
                ')\n'
                'rattle_binary(\n'
                '    name = "app2",\n'
                "    axioms = ('tuple.ax',),\n"
                ')\n',
                encoding="utf-8",
            )
            self.assertEqual(
                declared_axioms(crate),
                {"single.ax", "double.ax", "tuple.ax"},
            )

    def test_ignores_comments_and_strings_in_dialect_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crate = Path(tmp)
            src = crate / "src"
            src.mkdir()
            (src / "main.rt").write_text(
                '//! No union or static mut or asm! here.\n'
                '/* repr(packed) and #[proc_macro] and include_bytes!("x") */\n'
                'fn main() {\n'
                '    let _a = "union static mut asm! repr(packed)";\n'
                '    let _b = r#"union /* still string */"#;\n'
                '}\n',
                encoding="utf-8",
            )
            self.assertEqual(scan_dialect(crate), [])

    def test_ignores_target_and_git_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crate = Path(tmp)
            (crate / "src").mkdir()
            (crate / "src" / "main.rt").write_text("fn main() {}\n", encoding="utf-8")
            (crate / "target" / "debug" / "build").mkdir(parents=True)
            (crate / "target" / "debug" / "build" / "gen.rs").write_text(
                "union Generated { x: u8 }\n", encoding="utf-8"
            )
            (crate / "target" / "BUILD.bazel").write_text("proved = False\n", encoding="utf-8")
            (crate / "target" / "cached.axioms").write_text("axiom fake\n", encoding="utf-8")
            (crate / ".git").mkdir()
            (crate / ".git" / "junk.rs").write_text("static mut X: u8 = 0;\n", encoding="utf-8")
            self.assertEqual(scan_dialect(crate), [])
            self.assertEqual(scan_unproved(crate), [])
            self.assertEqual(declared_axioms(crate), set())


if __name__ == "__main__":
    unittest.main()
