import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from dual_build import parse_axioms  # noqa: E402


class DualBuildTests(unittest.TestCase):
    def test_parse_axioms_valid(self) -> None:
        self.assertEqual(parse_axioms("foo, bar.baz qux_1"), ["foo", "bar.baz", "qux_1"])
        self.assertEqual(parse_axioms(""), [])

    def test_parse_axioms_rejects_flags_and_shell_chars(self) -> None:
        for bad in ("--unproved", "-v", "foo;rm", "$(id)", "a/b"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                parse_axioms(bad)


if __name__ == "__main__":
    unittest.main()
