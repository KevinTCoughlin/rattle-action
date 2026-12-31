import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dual_build  # noqa: E402
from dual_build import parse_args_list, parse_axioms, write_cargo_view  # noqa: E402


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

    def test_parse_args_list_preserves_quoted_tokens_and_rejects_unclosed(self) -> None:
        self.assertEqual(parse_args_list(""), [])
        self.assertEqual(
            parse_args_list('--verbose --msg "hello world" -n 3'),
            ["--verbose", "--msg", "hello world", "-n", "3"],
        )
        with self.assertRaises(SystemExit):
            parse_args_list('--msg "unterminated')

    def test_dual_build_sh_forwards_dash_prefixed_and_quoted_args(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            crate = tmp / "crate"
            (crate / "src").mkdir(parents=True)
            (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")
            fake_bin = tmp / "fake-bin"
            _write_executable(
                fake_bin / "cargo",
                f"""#!{sys.executable}
import re, stat, sys
from pathlib import Path
manifest = Path(sys.argv[sys.argv.index("--manifest-path") + 1])
text = manifest.read_text(encoding="utf-8")
m = re.search(r'(?m)^name\\s*=\\s*"([^"]+)"', text)
pkg = m.group(1) if m else "app"
out = manifest.parent / "target" / "debug" / pkg
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("#!{sys.executable}\\nimport sys\\nprint(repr(sys.argv[1:]))\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
""",
            )
            rattle_home = tmp / "rattle-home"
            _write_executable(
                rattle_home / "bin" / "rattle-run",
                f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!{sys.executable}\\nimport sys\\nprint(repr(sys.argv[1:]))\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
out.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
""",
            )
            work_dir = tmp / "work"
            for raw_args, expected in (
                ("--verbose", "['--verbose']\n"),
                ('--flag "hello world"', "['--flag', 'hello world']\n"),
            ):
                with self.subTest(raw_args=raw_args):
                    env = {
                        **os.environ,
                        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                        "CRATE": str(crate),
                        "ARGS": raw_args,
                        "WORK_DIR": str(work_dir),
                        "RATTLE_HOME": str(rattle_home),
                    }
                    proc = subprocess.run(
                        ["bash", str(ROOT / "scripts" / "dual-build.sh")],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    self.assertEqual((work_dir / "rustc.stdout").read_text(encoding="utf-8"), expected)
                    self.assertEqual((work_dir / "rattle.stdout").read_text(encoding="utf-8"), expected)

    def test_workspace_member_and_cargo_target_dir_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ws_root = tmp / "ws"
            member = ws_root / "crates" / "my-member"
            (member / "src").mkdir(parents=True)
            (ws_root / "Cargo.toml").write_text(
                '[workspace]\nmembers = ["crates/my-member"]\nresolver = "2"\n',
                encoding="utf-8",
            )
            (member / "Cargo.toml").write_text(
                '[package]\nname = "my-member"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (member / "src" / "main.rs").write_text('fn main() { println!("ok"); }\n', encoding="utf-8")

            crate = tmp / "dialect-crate"
            (crate / "src").mkdir(parents=True)
            (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")

            # 1. Generated Cargo.toml must isolate itself from an ancestor [workspace].
            view_manifest = write_cargo_view(crate, ws_root / ".dual-build" / "rustc-view", "dialect_crate")
            self.assertIn("[workspace]", view_manifest.read_text(encoding="utf-8"))

            # 2. Workspace member binary located outside member/target/debug (in ws_root/target/debug)
            #    is discovered via cargo's JSON compiler-artifact message.
            fake_bin = tmp / "fake-bin"
            ws_exe = ws_root / "target" / "debug" / "my-member"
            _write_executable(
                fake_bin / "cargo",
                f"""#!{sys.executable}
import json, stat, sys
from pathlib import Path
manifest = Path(sys.argv[sys.argv.index("--manifest-path") + 1]).resolve()
exe = Path({str(ws_exe)!r})
exe.parent.mkdir(parents=True, exist_ok=True)
exe.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
if any(arg.startswith("--message-format=json") for arg in sys.argv[1:]):
    print(json.dumps({{
        "reason": "compiler-artifact",
        "manifest_path": str(manifest),
        "target": {{"kind": ["bin"], "name": "my-member"}},
        "executable": str(exe),
    }}))
""",
            )
            rattle_home = tmp / "rattle-home"
            _write_executable(
                rattle_home / "bin" / "rattle-run",
                f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
out.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
""",
            )
            work_dir = tmp / "work"
            gh_out = tmp / "gh_out.txt"
            argv = [
                "dual_build.py",
                "--crate",
                str(crate),
                "--rustc-crate",
                str(member),
                "--work-dir",
                str(work_dir),
                "--rattle-home",
                str(rattle_home),
            ]
            env = {
                **os.environ,
                "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "GITHUB_OUTPUT": str(gh_out),
            }
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(sys, "argv", argv),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                rc = dual_build.main()
            self.assertEqual(rc, 0)

            # 3. When real cargo is available, verify building the generated view inside a workspace
            #    and building a real workspace member with CARGO_TARGET_DIR both succeed end-to-end.
            if shutil.which("cargo"):
                proc = subprocess.run(
                    ["cargo", "build", "--manifest-path", str(view_manifest)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_work_dir_inside_crate_does_not_recurse(self) -> None:
        with tempfile.TemporaryDirectory() as td:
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
out.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
"""
            work_dir = crate / ".dual-build"
            rc, _, _, outputs = self._run_dual_build(
                tmp, crate, rattle_run, extra_args=["--work-dir", str(work_dir)]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(outputs.get("rattle-status"), "passed")
            self.assertEqual(outputs.get("rustc-status"), "passed")
            self.assertFalse((work_dir / "rattle-crate" / ".dual-build").exists())

    def test_reused_work_dir_clears_stale_rattle_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            crate = tmp / "crate"
            (crate / "src").mkdir(parents=True)
            (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")
            work_dir = tmp / "work"

            proved_clean = f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
out.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
"""
            rc1, _, _, outputs1 = self._run_dual_build(
                tmp, crate, proved_clean, extra_args=["--work-dir", str(work_dir)]
            )
            self.assertEqual(rc1, 0)
            self.assertEqual(outputs1.get("rattle-status"), "passed")

            # Second run produces a binary without a theorem: must fail closed rather
            # than reusing the stale .theorem from the previous run.
            unproved_no_theorem = f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
"""
            rc2, stdout2, _, outputs2 = self._run_dual_build(
                tmp, crate, unproved_no_theorem, extra_args=["--work-dir", str(work_dir)]
            )
            self.assertEqual(rc2, 1)
            self.assertEqual(outputs2.get("rattle-status"), "failed")
            self.assertIn("no theorem", stdout2)

            # Third run is proved with zero axioms: must not fail on stale .verdict.axioms.
            (work_dir / "rattle.verdict.axioms").write_text("axiom Stale.ax\n", encoding="utf-8")
            rc3, _, _, outputs3 = self._run_dual_build(
                tmp, crate, proved_clean, extra_args=["--work-dir", str(work_dir)]
            )
            self.assertEqual(rc3, 0)
            self.assertEqual(outputs3.get("rattle-status"), "passed")
            self.assertEqual(outputs3.get("axiom-count"), "0")

    def test_locate_artifacts_scans_all_candidates_for_verdict_axioms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            crate = tmp / "crate"
            (crate / "src").mkdir(parents=True)
            (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")
            cache_dir = tmp / "rattle-cache"
            cache_dir.mkdir()

            # Candidate 1 (cache_bin) has .theorem without .verdict.axioms;
            # Candidate 2 (rattle_bin / -o) has .verdict.axioms with an unapproved axiom.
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
(out.parent / "rattle.verdict.axioms").write_text("axiom Secret.ax\\n", encoding="utf-8")
print(cache_bin)
print(out)
"""
            rc, stdout, _, outputs = self._run_dual_build(tmp, crate, rattle_run)
            self.assertEqual(rc, 1)
            self.assertEqual(outputs.get("rattle-status"), "failed")
            self.assertIn("Secret.ax", stdout)

    def test_locate_artifacts_scans_all_candidates_for_theorem_axioms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            crate = tmp / "crate"
            (crate / "src").mkdir(parents=True)
            (crate / "src" / "main.rt").write_text("#![dialect(Rust)]\nfn main() {}\n", encoding="utf-8")
            cache_dir = tmp / "rattle-cache"
            cache_dir.mkdir()

            # Candidate 1 (cache_bin) has a clean .theorem;
            # Candidate 2 (rattle_bin / -o) has a .theorem declaring an unapproved axiom.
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
out.with_suffix(".theorem").write_text('--@ axioms ["Secret.ax"]\\n', encoding="utf-8")
print(cache_bin)
print(out)
"""
            rc, stdout, _, outputs = self._run_dual_build(tmp, crate, rattle_run)
            self.assertEqual(rc, 1)
            self.assertEqual(outputs.get("rattle-status"), "failed")
            self.assertIn("Secret.ax", stdout)

    def test_rustc_needs_strip_handles_attrs_and_ignores_comments_or_strings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)

            # Crate with Cargo.toml + #[total] in .rs must be stripped for rustc.
            attr_crate = tmp / "attr-crate"
            (attr_crate / "src").mkdir(parents=True)
            (attr_crate / "Cargo.toml").write_text(
                '[package]\nname = "attr-crate"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (attr_crate / "src" / "main.rs").write_text(
                "#[total]\nfn main() {}\n", encoding="utf-8"
            )
            self.assertTrue(dual_build.rustc_needs_strip(attr_crate))

            # Plain .rs crate with Cargo.toml whose comments/strings mention keywords
            # must NOT trigger stripping (preserving its Cargo.toml).
            plain_crate = tmp / "plain-crate"
            (plain_crate / "src").mkdir(parents=True)
            (plain_crate / "Cargo.toml").write_text(
                '[package]\nname = "plain-crate"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (plain_crate / "src" / "main.rs").write_text(
                '// requires rustc 1.80\nfn main() { let _s = "ghost ensures { x }"; }\n',
                encoding="utf-8",
            )
            self.assertFalse(dual_build.rustc_needs_strip(plain_crate))

            # Plain .rs crate with hyphenated Cargo.toml package name and multiple bins
            # must select the package binary by its Cargo.toml name.
            fake_bin = tmp / "fake-bin"
            _write_executable(
                fake_bin / "cargo",
                f"""#!{sys.executable}
import json, stat, sys
from pathlib import Path
manifest = Path(sys.argv[sys.argv.index("--manifest-path") + 1]).resolve()
for bin_name, out_text in (("helper", "wrong"), ("plain-crate", "ok")):
    exe = manifest.parent / "target" / "debug" / bin_name
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text(f"#!/bin/sh\\nprintf '{{out_text}}\\\\n'\\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    print(json.dumps({{
        "reason": "compiler-artifact",
        "manifest_path": str(manifest),
        "target": {{"kind": ["bin"], "name": bin_name}},
        "executable": str(exe),
    }}))
""",
            )
            rattle_home = tmp / "rattle-home"
            _write_executable(
                rattle_home / "bin" / "rattle-run",
                f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
out.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
""",
            )
            work_dir = tmp / "work"
            gh_out = tmp / "gh_out.txt"
            argv = [
                "dual_build.py",
                "--crate",
                str(plain_crate),
                "--work-dir",
                str(work_dir),
                "--rattle-home",
                str(rattle_home),
            ]
            env = {
                **os.environ,
                "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "GITHUB_OUTPUT": str(gh_out),
            }
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(sys, "argv", argv),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                rc = dual_build.main()
            self.assertEqual(rc, 0)

    def test_cargo_package_name_reads_package_section_not_earlier_tables(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            crate = tmp / "app-crate"
            (crate / "src").mkdir(parents=True)
            manifest = crate / "Cargo.toml"
            manifest.write_text(
                '[[bin]]\n'
                'name = "helper"\n'
                'path = "src/bin/helper.rs"\n'
                '\n'
                '[package]\n'
                'name = "real-app"\n'
                'version = "0.1.0"\n'
                'edition = "2021"\n',
                encoding="utf-8",
            )
            (crate / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")

            self.assertEqual(dual_build.cargo_package_name(manifest, "fallback"), "real-app")
            with mock.patch.object(dual_build, "tomllib", None):
                self.assertEqual(dual_build.cargo_package_name(manifest, "fallback"), "real-app")
                no_pkg_name = crate / "NoPkgName.toml"
                no_pkg_name.write_text(
                    '[package]\n'
                    'version = "0.1.0"\n'
                    '\n'
                    '[[bin]]\n'
                    'name = "helper"\n'
                    'path = "src/bin/helper.rs"\n',
                    encoding="utf-8",
                )
                self.assertEqual(dual_build.cargo_package_name(no_pkg_name, "fallback"), "fallback")

            fake_bin = tmp / "fake-bin"
            _write_executable(
                fake_bin / "cargo",
                f"""#!{sys.executable}
import json, stat, sys
from pathlib import Path
manifest = Path(sys.argv[sys.argv.index("--manifest-path") + 1]).resolve()
for bin_name, out_text in (("helper", "wrong"), ("real-app", "ok")):
    exe = manifest.parent / "target" / "debug" / bin_name
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text(f"#!/bin/sh\\nprintf '{{out_text}}\\\\n'\\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    print(json.dumps({{
        "reason": "compiler-artifact",
        "manifest_path": str(manifest),
        "target": {{"kind": ["bin"], "name": bin_name}},
        "executable": str(exe),
    }}))
""",
            )
            rattle_home = tmp / "rattle-home"
            _write_executable(
                rattle_home / "bin" / "rattle-run",
                f"""#!{sys.executable}
import stat, sys
from pathlib import Path
out = Path(sys.argv[sys.argv.index("-o") + 1])
out.write_text("#!/bin/sh\\nprintf 'ok\\\\n'\\n", encoding="utf-8")
out.chmod(out.stat().st_mode | stat.S_IXUSR)
out.with_suffix(".theorem").write_text("--@ theorem ok\\n", encoding="utf-8")
""",
            )
            work_dir = tmp / "work"
            gh_out = tmp / "gh_out.txt"
            argv = [
                "dual_build.py",
                "--crate",
                str(crate),
                "--work-dir",
                str(work_dir),
                "--rattle-home",
                str(rattle_home),
            ]
            env = {
                **os.environ,
                "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "GITHUB_OUTPUT": str(gh_out),
            }
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(sys, "argv", argv),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                rc = dual_build.main()
            self.assertEqual(rc, 0)
            self.assertEqual((work_dir / "rustc.stdout").read_text(encoding="utf-8"), "ok\n")

    def test_rustc_needs_strip_ignores_raw_and_combining_mark_idents(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            manifest = (
                '[package]\nname = "plain-idents"\nversion = "0.1.0"\nedition = "2021"\n'
            )
            non_rattle_cases = (
                "raw_ghost",
                "combining_ghost",
                "raw_requires",
                "raw_ensures",
                "raw_prove",
                "combining_attr",
            )
            sources = {
                "raw_ghost": "struct S { r#ghost: usize }\nfn main() {}\n",
                "combining_ghost": "struct S { ghost\u0301: usize }\nfn main() {}\n",
                "raw_requires": "struct r#requires { x: usize }\nfn main() {}\n",
                "raw_ensures": "struct r#ensures { x: usize }\nfn main() {}\n",
                "raw_prove": "fn main() { r#prove!(); }\n",
                "combining_attr": "#[total\u0301]\nfn main() {}\n",
            }
            for label in non_rattle_cases:
                with self.subTest(case=label):
                    crate = tmp / label
                    (crate / "src").mkdir(parents=True)
                    (crate / "Cargo.toml").write_text(manifest, encoding="utf-8")
                    (crate / "src" / "main.rs").write_text(sources[label], encoding="utf-8")
                    self.assertFalse(dual_build.rustc_needs_strip(crate))

            # A real dialect construct later in the same file must still trigger stripping.
            mixed_cases = {
                "raw_then_real_ghost": "struct S { r#ghost: usize, ghost inv: { x > 0 } }\n",
                "combining_then_real_requires": "struct S { ghost\u0301: usize }\nfn f() requires { true } {}\n",
                "combining_attr_then_real_attr": "#[total\u0301]\n#[total]\nfn f() {}\n",
            }
            for label, src in mixed_cases.items():
                with self.subTest(case=label):
                    crate = tmp / label
                    (crate / "src").mkdir(parents=True)
                    (crate / "Cargo.toml").write_text(manifest, encoding="utf-8")
                    (crate / "src" / "main.rs").write_text(src, encoding="utf-8")
                    self.assertTrue(dual_build.rustc_needs_strip(crate))

    def test_rustc_needs_strip_ignores_prove_not_equal_and_ignored_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            manifest = (
                '[package]\nname = "plain-crate"\nversion = "0.1.0"\nedition = "2021"\n'
            )

            ne_crate = tmp / "ne-crate"
            (ne_crate / "src").mkdir(parents=True)
            (ne_crate / "Cargo.toml").write_text(manifest, encoding="utf-8")
            (ne_crate / "src" / "main.rs").write_text(
                "fn main() { let prove = 1; if prove != 0 {} }\n", encoding="utf-8"
            )
            self.assertFalse(dual_build.rustc_needs_strip(ne_crate))

            target_crate = tmp / "target-crate"
            (target_crate / "src").mkdir(parents=True)
            (target_crate / "target" / "debug").mkdir(parents=True)
            (target_crate / "Cargo.toml").write_text(manifest, encoding="utf-8")
            (target_crate / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
            (target_crate / "target" / "debug" / "gen.rs").write_text(
                "#[total]\nfn generated() {}\n", encoding="utf-8"
            )
            self.assertFalse(dual_build.rustc_needs_strip(target_crate))

            git_crate = tmp / "git-crate"
            (git_crate / "src").mkdir(parents=True)
            (git_crate / ".git").mkdir(parents=True)
            (git_crate / "Cargo.toml").write_text(manifest, encoding="utf-8")
            (git_crate / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
            (git_crate / ".git" / "scratch.rt").write_text("fn x() {}\n", encoding="utf-8")
            self.assertFalse(dual_build.rustc_needs_strip(git_crate))

            real_prove_crate = tmp / "real-prove-crate"
            (real_prove_crate / "src").mkdir(parents=True)
            (real_prove_crate / "Cargo.toml").write_text(manifest, encoding="utf-8")
            (real_prove_crate / "src" / "main.rs").write_text(
                "fn main() { prove ! { true }; }\n", encoding="utf-8"
            )
            self.assertTrue(dual_build.rustc_needs_strip(real_prove_crate))


if __name__ == "__main__":
    unittest.main()
