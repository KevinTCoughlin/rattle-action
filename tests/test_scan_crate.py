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

    def test_starlark_comments_do_not_hide_axioms_or_trigger_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crate = Path(tmp)
            (crate / "BUILD.bazel").write_text(
                "# Never set proved = False; dual-build requires proved verdicts.\n"
                "rattle_binary(\n"
                '    name = "app",\n'
                "    unproved = False,\n"
                '    # axioms = ["commented.ax"],\n'
                "    axioms = [\n"
                '        "first.ax",  # see [tracking issue]\n'
                '        "hidden.ax",\n'
                '        "hash#name.ax",\n'
                "    ],\n"
                ")\n",
                encoding="utf-8",
            )
            self.assertEqual(scan_unproved(crate), [])
            self.assertEqual(
                declared_axioms(crate),
                {"first.ax", "hidden.ax", "hash#name.ax"},
            )

    def test_declared_axioms_handles_concatenation_select_and_delimiters_in_strings(self) -> None:
        cases = [
            (
                'rattle_binary(name = "a", axioms = ["first.ax"] + ["bypass.ax"], deps = ["//d"])\n',
                {"first.ax", "bypass.ax"},
            ),
            (
                'rattle_binary(name = "a", axioms = ["a]b.ax", "hidden.ax"])\n',
                {"a]b.ax", "hidden.ax"},
            ),
            (
                'rattle_binary(name = "a", axioms = ("t1.ax",) + ("t2.ax",))\n',
                {"t1.ax", "t2.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = ["base.ax"] + select({\n'
                '        "//conditions:default": ["cond.ax", "p)q.ax"],\n'
                '    }),\n'
                ')\n',
                {"base.ax", "cond.ax", "p)q.ax"},
            ),
        ]
        for body, expected in cases:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                crate = Path(tmp)
                (crate / "BUILD.bazel").write_text(body, encoding="utf-8")
                self.assertEqual(declared_axioms(crate), expected)

    def test_declared_axioms_handles_starlark_if_else_expressions(self) -> None:
        cases = [
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = ["allowed.ax"] if False else ["secret.ax"],\n'
                ')\n',
                {"allowed.ax", "secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = [] if cond else select({\n'
                '        "//conditions:default": ["hidden.ax"],\n'
                '    }),\n'
                ')\n',
                {"hidden.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = ["a.ax"] if c1 else ["b.ax"] if c2 else ["c.ax"],\n'
                '    deps = ["//pkg:lib"],\n'
                ')\n',
                {"a.ax", "b.ax", "c.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = ["a.ax"] if ("else" == mode and (x if y else z)) else ["secret.ax"],\n'
                ')\n',
                {"a.ax", "secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = ["a.ax"],\n'
                '    deps = ["//pkg:lib"],\n'
                ')\n'
                'if cond:\n'
                '    x = ["not_an_axiom"] if flag else ["also_not_an_axiom"]\n',
                {"a.ax"},
            ),
        ]
        for body, expected in cases:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                crate = Path(tmp)
                (crate / "BUILD.bazel").write_text(body, encoding="utf-8")
                self.assertEqual(declared_axioms(crate), expected)

    def test_declared_axioms_handles_postfix_subscript_methods_and_repetition(self) -> None:
        cases = [
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = CONFIG["default"] + ["secret.ax"],\n'
                ')\n',
                {"secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = CONFIG["default"] if cond else ["secret.ax"],\n'
                ')\n',
                {"secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = ["allowed.ax"] * 2 + ["secret.ax"],\n'
                ')\n',
                {"allowed.ax", "secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = ["allowed.ax"].copy() + ["secret.ax"],\n'
                ')\n',
                {"allowed.ax", "secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = get_axioms(flag)[0] + ["secret.ax"],\n'
                ')\n',
                {"secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = CONFIG["group"].get("extra", ["secret.ax"]),\n'
                ')\n',
                {"extra", "secret.ax"},
            ),
            (
                'rattle_binary(\n'
                '    name = "a",\n'
                '    axioms = {"k": ["hidden.ax"]}["k"] + ["secret.ax"],\n'
                ')\n',
                {"hidden.ax", "secret.ax"},
            ),
        ]
        for body, expected in cases:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                crate = Path(tmp)
                (crate / "BUILD.bazel").write_text(body, encoding="utf-8")
                self.assertEqual(declared_axioms(crate), expected)

    def test_scan_dialect_rejects_repr_c_packed_and_allows_unpacked(self) -> None:
        for src in (
            "#[repr(C, packed)]\nstruct S(u8, u32);\n",
            "#[repr(C, packed(1))]\nstruct S(u8, u32);\n",
            "#[repr(align(2), packed)]\nstruct S(u8, u32);\n",
        ):
            with self.subTest(src=src), tempfile.TemporaryDirectory() as tmp:
                crate = Path(tmp)
                (crate / "src").mkdir()
                (crate / "src" / "main.rt").write_text(src, encoding="utf-8")
                errors = scan_dialect(crate)
                self.assertTrue(any("repr(packed)" in err for err in errors), errors)

        with tempfile.TemporaryDirectory() as tmp:
            crate = Path(tmp)
            (crate / "src").mkdir()
            (crate / "src" / "main.rt").write_text(
                "#[repr(C)]\nstruct S(u8, u32);\nfn my_repr(packed: bool) -> bool { packed }\n",
                encoding="utf-8",
            )
            self.assertEqual(scan_dialect(crate), [])


if __name__ == "__main__":
    unittest.main()
