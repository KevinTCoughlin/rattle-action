import sys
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


if __name__ == "__main__":
    unittest.main()
