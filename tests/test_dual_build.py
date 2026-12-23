import io
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dual_build  # noqa: E402
from dual_build import parse_axioms  # noqa: E402


def _write_executable(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _make_fake_cargo(bin_dir: Path, stdout_text: str = "ok\n") -> Path:
    return _write_executable(
        bin_dir / "cargo",
        f"""#!{sys.executable}
import os, re, stat, sys
from pathlib import Path

manifest = None
args = sys.argv[1:]
for idx, arg in enumerate(args):
    if arg == "--manifest-path" and idx + 1 < len(args):
        manifest = Path(args[idx + 1])
if manifest is None:
    sys.exit(2)
text = manifest.read_text(encoding="utf-8")
m = re.search(r'(?m)^name\\s*=\\s*"([^"]+)"', text)
pkg = m.group(1) if m else "app"
out = manifest.parent / "target" / "debug" / pkg
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("#!/bin/sh\\nprintf '%s' {stdout_text!r}\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
""",
    )


class DualBuildTests(unittest.TestCase):
    def test_parse_axioms_valid(self) -> None:
        self.assertEqual(parse_axioms("foo, bar.baz qux_1"), ["foo", "bar.baz", "qux_1"])
        self.assertEqual(parse_axioms(""), [])

    def test_parse_axioms_rejects_flags_and_shell_chars(self) -> None:
        for bad in ("--unproved", "-v", "foo;rm", "$(id)", "a/b"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                parse_axioms(bad)

    def _run_dual_build(
        self,
        tmp: Path,
        crate: Path,
        rattle_run_body: str,
        extra_args: list[str] | None = None,
    ) -> tuple[int, str, str, dict[str, str]]:
        fake_bin = tmp / "fake-bin"
        _make_fake_cargo(fake_bin)
        rattle_home = tmp / "rattle-home"
        _write_executable(rattle_home / "bin" / "rattle-run", rattle_run_body)
        work_dir = tmp / "work"
        gh_out = tmp / "github_output.txt"
        gh_summary = tmp / "github_summary.md"
        argv = [
            "dual_build.py",
            "--crate",
            str(crate),
            "--work-dir",
            str(work_dir),
            "--rattle-home",
            str(rattle_home),
            *(extra_args or []),
        ]
        env = {
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "GITHUB_OUTPUT": str(gh_out),
            "GITHUB_STEP_SUMMARY": str(gh_summary),
        }
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(sys, "argv", argv),
            redirect_stdout(stdout_buf),
            redirect_stderr(stderr_buf),
        ):
            rc = dual_build.main()
        outputs: dict[str, str] = {}
        if gh_out.is_file():
            for line in gh_out.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    outputs[k] = v
        return rc, stdout_buf.getvalue(), stderr_buf.getvalue(), outputs

    def test_harness_dialect_violation_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            crate = tmp / "crate"
            (crate / "src").mkdir(parents=True)
            (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")
            bad_harness = tmp / "bad_harness.rt"
            bad_harness.write_text("#![dialect(Rust)]\nunion Bad { x: u8 }\nfn main() {}\n", encoding="utf-8")
            rattle_run = f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
out.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
"""
            rc, stdout, _, outputs = self._run_dual_build(
                tmp, crate, rattle_run, extra_args=["--harness", str(bad_harness)]
            )
            self.assertEqual(rc, 1)
            self.assertEqual(outputs.get("rustc-status"), "skipped")
            self.assertEqual(outputs.get("rattle-status"), "failed")
            self.assertIn("union", stdout)

    def test_conditional_verdict_enforces_axioms_fail_closed(self) -> None:
        cases = [
            (
                "indented_stderr_axiom",
                "--@ theorem ok\n",
                "verdict is conditional: its proofs may use these axioms:\n  axiom Secret.ax\n",
                [],
            ),
            (
                "extra_stderr_axiom_when_theorem_has_allowed",
                '--@ axioms ["Allowed.ax"]\n',
                "verdict is conditional: its proofs may use these axioms:\n  axiom Extra.ax\n",
                ["--axioms", "Allowed.ax"],
            ),
            (
                "unparseable_conditional_verdict",
                "--@ theorem ok\n",
                "verdict is conditional: its proofs may use these axioms\n",
                [],
            ),
        ]
        for label, theorem_text, stderr_text, extra_args in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                crate = tmp / "crate"
                (crate / "src").mkdir(parents=True)
                (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")
                rattle_run = f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
out.with_suffix(".theorem").write_text({theorem_text!r}, encoding="utf-8")
sys.stderr.write({stderr_text!r})
"""
                rc, _, _, outputs = self._run_dual_build(tmp, crate, rattle_run, extra_args=extra_args)
                self.assertEqual(rc, 1, f"expected fail-closed exit for {label}")
                self.assertEqual(outputs.get("rattle-status"), "failed")

    def test_locate_theorem_across_multiple_printed_bin_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            crate = tmp / "crate"
            (crate / "src").mkdir(parents=True)
            (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")
            cache_dir = tmp / "rattle-cache"
            cache_dir.mkdir()
            rattle_run = f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
cache_bin = Path({str(cache_dir / 'crate.bin')!r})
cache_bin.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
cache_bin.chmod(cache_bin.stat().st_mode | stat.S_IXUSR)
cache_bin.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
print(cache_bin)
print(out)
"""
            rc, _, _, outputs = self._run_dual_build(tmp, crate, rattle_run)
            self.assertEqual(rc, 0)
            self.assertEqual(outputs.get("rattle-status"), "passed")
            self.assertEqual(outputs.get("rustc-status"), "passed")


if __name__ == "__main__":
    unittest.main()
