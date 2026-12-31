#!/usr/bin/env python3
"""Build and run one dialect crate with rustc and proved rattle, then compare."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 fallback
    tomllib = None
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from scan_crate import (  # noqa: E402
    AXIOM_LINE,
    _strip_comments_and_strings,
    declared_axioms,
    iter_sources,
    parse_axiom_file,
    scan_dialect,
    scan_unproved,
)
from strip_dialect import ATTRS, _is_ident_char, strip_source, strip_tree  # noqa: E402

THEOREM_AXIOMS = re.compile(r"--@ axioms \[([^\]]*)\]")
CONDITIONAL_VERDICT = "conditional: its proofs may use these axioms"
RATTLE_ATTR_RE = re.compile(
    r"#!?\[\s*(?:" + "|".join(re.escape(attr) for attr in ATTRS) + r")"
)
RATTLE_SYNTAX_RE = re.compile(r"(?:requires|ensures)\s*\{|(?P<kw>ghost)|prove\s*!(?!=)")


def die(message: str, code: int = 1) -> None:
    print(f"dual-build: {message}", file=sys.stderr)
    raise SystemExit(code)


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, text=True, **kwargs)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def crate_name(path: Path) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", path.name)
    if not name or name[0].isdigit():
        name = f"_{name}"
    return name


def find_entry(crate: Path) -> Path:
    for candidate in (crate / "src" / "main.rt", crate / "src" / "main.rs"):
        if candidate.is_file():
            return candidate
    die(f"{crate} has no src/main.rt or src/main.rs")
    raise AssertionError


def copy_crate(src: Path, dst: Path, exclude: Path | None = None) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    src_resolved = src.resolve()
    dst_resolved = dst.resolve()
    excluded = {dst_resolved}
    if exclude is not None:
        excluded.add(exclude.resolve())

    def _ignore(dirpath: str, names: list[str]) -> set[str]:
        ignored = {name for name in names if name in {"target", ".git"}}
        base = Path(dirpath).resolve()
        for name in names:
            if (base / name) in excluded:
                ignored.add(name)
        return ignored

    shutil.copytree(src_resolved, dst_resolved, ignore=_ignore)


def apply_harness(crate: Path, harness: Path | None) -> None:
    if harness is None:
        return
    if not harness.is_file():
        die(f"harness {harness} is not a file")
    src = crate / "src"
    src.mkdir(parents=True, exist_ok=True)
    suffix = ".rt" if harness.suffix == ".rt" else ".rs"
    for stale in (src / "main.rt", src / "main.rs"):
        if stale.exists():
            stale.unlink()
    shutil.copy2(harness, src / f"main{suffix}")


def write_cargo_view(dialect_crate: Path, cargo_dir: Path, name: str) -> Path:
    if cargo_dir.exists():
        shutil.rmtree(cargo_dir)
    src_dst = cargo_dir / "src"
    src_src = dialect_crate / "src"
    if not src_src.is_dir():
        die(f"{dialect_crate} has no src/ directory")
    strip_tree(src_src, src_dst)
    # Prefer .rt when both a stripped .rt and an original .rs would collide.
    for rt in src_src.rglob("*.rt"):
        rel = rt.relative_to(src_src).with_suffix(".rs")
        (src_dst / rel).write_text(strip_source(rt.read_text(encoding="utf-8")), encoding="utf-8")
    if not (src_dst / "main.rs").is_file():
        die("rustc view has no src/main.rs after stripping dialect sources")
    cargo_dir.mkdir(parents=True, exist_ok=True)
    (cargo_dir / "Cargo.toml").write_text(
        "\n".join(
            [
                "[package]",
                f'name = "{name}"',
                'version = "0.0.0"',
                'edition = "2021"',
                "publish = false",
                "",
                "[workspace]",
                "",
                "[[bin]]",
                f'name = "{name}"',
                'path = "src/main.rs"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return cargo_dir / "Cargo.toml"


def cargo_bin_from_json(stdout: str, manifest: Path, name: str) -> Path | None:
    resolved_manifest = manifest.resolve()
    matches: list[tuple[str, Path]] = []
    for line in stdout.splitlines():
        if not line.startswith("{"):
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("reason") != "compiler-artifact":
            continue
        executable = msg.get("executable")
        if not executable:
            continue
        target = msg.get("target") or {}
        if "bin" not in target.get("kind", []):
            continue
        manifest_path = msg.get("manifest_path")
        if manifest_path and Path(manifest_path).resolve() != resolved_manifest:
            continue
        exe_path = Path(executable)
        if exe_path.is_file():
            matches.append((str(target.get("name", "")), exe_path))
    for target_name, exe_path in matches:
        if target_name == name:
            return exe_path
    if len(matches) == 1:
        return matches[0][1]
    return None


def cargo_bin(manifest: Path, name: str, cargo_stdout: str = "") -> Path:
    from_json = cargo_bin_from_json(cargo_stdout, manifest, name)
    if from_json is not None:
        return from_json
    target_root = (
        Path(os.environ["CARGO_TARGET_DIR"])
        if os.environ.get("CARGO_TARGET_DIR")
        else manifest.parent / "target"
    )
    target = target_root / "debug" / name
    if target.is_file():
        return target
    # cargo may use the package name from an existing manifest
    debug = target_root / "debug"
    if debug.is_dir():
        bins = [p for p in debug.iterdir() if p.is_file() and os.access(p, os.X_OK) and not p.suffix]
        if len(bins) == 1:
            return bins[0]
    raise RuntimeError(f"cargo did not produce an executable for {manifest}")


def existing_cargo_manifest(crate: Path) -> Path | None:
    manifest = crate / "Cargo.toml"
    return manifest if manifest.is_file() else None


def cargo_package_name(manifest: Path, fallback: str) -> str:
    cargo_toml = manifest.read_text(encoding="utf-8")
    if tomllib is not None:
        try:
            data = tomllib.loads(cargo_toml)
        except tomllib.TOMLDecodeError:
            return fallback
        package = data.get("package")
        if isinstance(package, dict) and isinstance(package.get("name"), str) and package["name"]:
            return package["name"]
        return fallback
    section = ""
    for line in cargo_toml.splitlines():
        header = re.match(r"^\s*(\[\[[^\]]+\]\]|\[[^\]]+\])\s*(?:#.*)?$", line)
        if header:
            section = header.group(1).strip()
            continue
        if section == "[package]":
            match = re.match(r'^\s*name\s*=\s*"([^"]+)"', line)
            if match:
                return match.group(1)
    return fallback


def _has_rattle_syntax(code: str) -> bool:
    for match in RATTLE_ATTR_RE.finditer(code):
        end = match.end()
        if end < len(code) and _is_ident_char(code[end]):
            continue
        return True
    for match in RATTLE_SYNTAX_RE.finditer(code):
        start = match.start()
        if start >= 2 and code[start - 2 : start] == "r#" and (start == 2 or not _is_ident_char(code[start - 3])):
            continue
        if start > 0 and _is_ident_char(code[start - 1]):
            continue
        if match.group("kw") is not None and match.end() < len(code) and _is_ident_char(code[match.end()]):
            continue
        return True
    return False


def rustc_needs_strip(crate: Path) -> bool:
    for path in iter_sources(crate):
        if path.suffix == ".rt":
            return True
        code = _strip_comments_and_strings(path.read_text(encoding="utf-8"))
        if _has_rattle_syntax(code):
            return True
    return existing_cargo_manifest(crate) is None


def run_program(binary: Path, args: list[str], stdout_path: Path, stderr_path: Path) -> int:
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        proc = subprocess.run([str(binary), *args], stdout=out, stderr=err)
    return proc.returncode


def find_rattle_artifacts(binary: Path) -> tuple[Path | None, Path | None]:
    stem = binary.with_suffix("")
    # rattle-run copies the verdict to NAME.bin
    work = binary.parent
    name = binary.name[: -len(".bin")] if binary.name.endswith(".bin") else binary.stem
    theorem = work / f"{name}.theorem"
    axioms = work / f"{name}.verdict.axioms"
    if not theorem.is_file():
        theorem = stem.with_suffix(".theorem")
    return (theorem if theorem.is_file() else None, axioms if axioms.is_file() else None)


def locate_rattle_artifacts(stdout: str, rattle_bin: Path) -> tuple[list[Path], list[Path]]:
    candidates: list[Path] = []
    for line in stdout.splitlines():
        entry = line.strip()
        if entry.endswith(".bin"):
            candidate = Path(entry)
            if candidate.is_file() and candidate not in candidates:
                candidates.append(candidate)
    if rattle_bin not in candidates:
        candidates.append(rattle_bin)

    theorem_files: list[Path] = []
    axiom_files: list[Path] = []
    for candidate in candidates:
        theorem, axiom_file = find_rattle_artifacts(candidate)
        if theorem is not None and theorem not in theorem_files:
            theorem_files.append(theorem)
        if axiom_file is not None and axiom_file not in axiom_files:
            axiom_files.append(axiom_file)
    return (theorem_files, axiom_files)


def collect_verdict_axioms(
    theorem: Path | list[Path] | None,
    axiom_files: Path | list[Path] | None,
    combined_output: str,
) -> tuple[set[str], str | None]:
    if theorem is None:
        theorems: list[Path] = []
    elif isinstance(theorem, Path):
        theorems = [theorem]
    else:
        theorems = list(theorem)

    if axiom_files is None:
        files: list[Path] = []
    elif isinstance(axiom_files, Path):
        files = [axiom_files]
    else:
        files = list(axiom_files)

    found_axioms: set[str] = set()
    unparseable_file: Path | None = None
    for axiom_file in files:
        parsed_file_axioms = parse_axiom_file(axiom_file)
        found_axioms.update(parsed_file_axioms)
        if axiom_file.is_file() and not parsed_file_axioms and unparseable_file is None:
            unparseable_file = axiom_file

    for theorem_file in theorems:
        found_axioms |= theorem_axioms(theorem_file)
    is_conditional = CONDITIONAL_VERDICT in combined_output
    if is_conditional:
        found_axioms.update(AXIOM_LINE.findall(combined_output))
    if unparseable_file is not None:
        return (found_axioms, f"unexpected .axioms file {unparseable_file}")
    if is_conditional and not found_axioms:
        return (found_axioms, "conditional verdict reported axioms that could not be parsed")
    return (found_axioms, None)


def theorem_axioms(theorem: Path | None) -> set[str]:
    if theorem is None:
        return set()
    text = theorem.read_bytes().decode("latin1")
    names: set[str] = set()
    for block in THEOREM_AXIOMS.findall(text):
        for part in block.split(","):
            item = part.strip().strip('"')
            if item:
                names.add(item)
    return names


def write_summary(path: Path | None, rows: dict[str, str], notes: list[str]) -> None:
    lines = [
        "## Dual-build rustc + proved rattle",
        "",
        "| Check | Result |",
        "| --- | --- |",
    ]
    for key, value in rows.items():
        lines.append(f"| {key} | {value} |")
    if notes:
        lines.append("")
        lines.extend(f"- {note}" for note in notes)
    lines.append("")
    text = "\n".join(lines)
    print(text)
    if path is not None:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(text)


def write_output(key: str, value: str) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"{key}={value}\n")


def parse_args_list(raw: str) -> list[str]:
    if not raw.strip():
        return []
    try:
        return shlex.split(raw)
    except ValueError as exc:
        die(f"invalid args {raw!r}: {exc}")
        raise AssertionError


AXIOM_NAME = re.compile(r"^[A-Za-z0-9_.'-]+$")


def parse_axioms(raw: str) -> list[str]:
    parts: list[str] = []
    for chunk in re.split(r"[\s,]+", raw.strip()):
        if chunk:
            if chunk.startswith("-") or not AXIOM_NAME.fullmatch(chunk):
                die(f"invalid axiom name {chunk!r}")
            parts.append(chunk)
    return parts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crate", required=True, type=Path)
    parser.add_argument("--harness", type=Path)
    parser.add_argument("--args", default="")
    parser.add_argument("--axioms", default="")
    parser.add_argument("--rustc-crate", type=Path)
    parser.add_argument("--work-dir", type=Path, default=Path(".dual-build"))
    parser.add_argument("--rattle-home", type=Path, default=Path(os.environ.get("RATTLE_HOME", Path.home() / ".rattle")))
    ns = parser.parse_args()

    crate = ns.crate.resolve()
    if not crate.is_dir():
        die(f"crate {crate} is not a directory")

    allowed = parse_axioms(ns.axioms)
    allowed_set = set(allowed)
    work = ns.work_dir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    summary_path = Path(os.environ["GITHUB_STEP_SUMMARY"]) if os.environ.get("GITHUB_STEP_SUMMARY") else None

    status = {
        "rustc": "not run",
        "rattle": "not run",
        "axioms": "n/a",
        "parity": "n/a",
    }
    notes: list[str] = []
    exit_code = 0

    def finish() -> int:
        write_summary(
            summary_path,
            {
                "rustc status": status["rustc"],
                "proved rattle status": status["rattle"],
                "axiom count": status["axioms"],
                "digest parity": status["parity"],
            },
            notes,
        )
        write_output("rustc-status", status["rustc"])
        write_output("rattle-status", status["rattle"])
        write_output("axiom-count", status["axioms"])
        write_output("digest-parity", status["parity"])
        return exit_code

    rattle_crate = work / "rattle-crate"
    copy_crate(crate, rattle_crate, exclude=work)
    apply_harness(rattle_crate, ns.harness.resolve() if ns.harness else None)

    scan_errors = scan_dialect(rattle_crate) + scan_unproved(rattle_crate)
    unexpected_declared = sorted(declared_axioms(rattle_crate) - allowed_set)
    for name in unexpected_declared:
        scan_errors.append(f"unexpected axiom {name}")
    if scan_errors:
        status["rattle"] = "failed"
        status["rustc"] = "skipped"
        notes.extend(scan_errors)
        exit_code = 1
        return finish()

    find_entry(rattle_crate)

    prog_args = parse_args_list(ns.args)
    name = crate_name(crate)

    # rustc / cargo
    rustc_stdout = work / "rustc.stdout"
    rustc_stderr = work / "rustc.stderr"
    try:
        if ns.rustc_crate:
            rustc_root = ns.rustc_crate.resolve()
            manifest = existing_cargo_manifest(rustc_root)
            if manifest is None:
                die(f"rustc crate {rustc_root} has no Cargo.toml")
            built = run(
                [
                    "cargo",
                    "build",
                    "--manifest-path",
                    str(manifest),
                    "--message-format=json-render-diagnostics",
                    "--offline",
                ],
                capture_output=True,
            )
            if built.returncode != 0:
                built = run(
                    [
                        "cargo",
                        "build",
                        "--manifest-path",
                        str(manifest),
                        "--message-format=json-render-diagnostics",
                    ],
                    capture_output=True,
                )
            (work / "cargo-rustc.log").write_text(built.stdout + built.stderr, encoding="utf-8")
            if built.returncode != 0:
                print(built.stdout)
                print(built.stderr, file=sys.stderr)
                raise RuntimeError("cargo build failed for rustc crate")
            package = cargo_package_name(manifest, name)
            rustc_bin = cargo_bin(manifest, package, built.stdout)
        elif rustc_needs_strip(rattle_crate):
            manifest = write_cargo_view(rattle_crate, work / "rustc-view", name)
            built = run(
                [
                    "cargo",
                    "build",
                    "--manifest-path",
                    str(manifest),
                    "--message-format=json-render-diagnostics",
                ],
                capture_output=True,
            )
            (work / "cargo-rustc.log").write_text(built.stdout + built.stderr, encoding="utf-8")
            if built.returncode != 0:
                print(built.stdout)
                print(built.stderr, file=sys.stderr)
                raise RuntimeError("cargo build failed for stripped dialect source")
            package = cargo_package_name(manifest, name)
            rustc_bin = cargo_bin(manifest, package, built.stdout)
        else:
            manifest = existing_cargo_manifest(rattle_crate)
            assert manifest is not None
            built = run(
                [
                    "cargo",
                    "build",
                    "--manifest-path",
                    str(manifest),
                    "--message-format=json-render-diagnostics",
                ],
                capture_output=True,
            )
            (work / "cargo-rustc.log").write_text(built.stdout + built.stderr, encoding="utf-8")
            if built.returncode != 0:
                print(built.stdout)
                print(built.stderr, file=sys.stderr)
                raise RuntimeError("cargo build failed")
            package = cargo_package_name(manifest, name)
            rustc_bin = cargo_bin(manifest, package, built.stdout)
        rustc_code = run_program(rustc_bin, prog_args, rustc_stdout, rustc_stderr)
        if rustc_code != 0:
            status["rustc"] = f"failed (exit {rustc_code})"
            notes.append(f"rustc harness exited {rustc_code}")
            exit_code = 1
        else:
            status["rustc"] = "passed"
    except Exception as exc:  # noqa: BLE001
        status["rustc"] = "failed"
        notes.append(str(exc))
        exit_code = 1
        rustc_code = 1

    # proved rattle only — never fall back to --unproved
    rattle_run = ns.rattle_home / "bin" / "rattle-run"
    if not rattle_run.is_file():
        status["rattle"] = "failed"
        notes.append(f"no rattle-run at {rattle_run}")
        exit_code = 1
        return finish()

    rattle_bin = work / "rattle.bin"
    for stale in (rattle_bin, work / "rattle.theorem", work / "rattle.verdict.axioms"):
        if stale.exists():
            stale.unlink()
    cmd = [
        str(rattle_run),
        "--proved",
        "--build-only",
        "--name",
        name,
        "-o",
        str(rattle_bin),
    ]
    for axiom in allowed:
        cmd.extend(["--axiom", axiom])
    cmd.append(str(rattle_crate))
    env = os.environ.copy()
    env["RATTLE_HOME"] = str(ns.rattle_home)
    built = run(cmd, capture_output=True, env=env)
    (work / "rattle-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    print(built.stdout)
    if built.stderr:
        print(built.stderr, file=sys.stderr)
    combined = built.stdout + built.stderr
    if "checks no proof" in combined or "--unproved" in cmd:
        status["rattle"] = "failed"
        notes.append("refusing an unproved rattle fallback")
        exit_code = 1
        return finish()
    if built.returncode != 0 or not rattle_bin.is_file():
        status["rattle"] = "failed"
        if "aren't supported" in combined or "outside" in combined:
            notes.append("rattle rejected a construct outside its dialect")
        else:
            notes.append("proved rattle build failed (proofs or dialect)")
        exit_code = 1
        status["axioms"] = "n/a"
        return finish()

    # Locate theorem / axioms beside any cache binary printed by rattle-run, or the copied output.
    theorems, axiom_files = locate_rattle_artifacts(built.stdout, rattle_bin)
    if not theorems:
        status["rattle"] = "failed"
        notes.append("proved build produced no theorem; refusing an unproved result")
        exit_code = 1
        return finish()

    found_axioms, axiom_error = collect_verdict_axioms(theorems, axiom_files, combined)
    status["axioms"] = str(len(found_axioms))
    unexpected = sorted(found_axioms - allowed_set)
    if unexpected:
        status["rattle"] = "failed"
        notes.append("unexpected axioms: " + ", ".join(unexpected))
        exit_code = 1
        return finish()
    if axiom_error:
        status["rattle"] = "failed"
        notes.append(axiom_error)
        exit_code = 1
        return finish()

    rattle_stdout = work / "rattle.stdout"
    rattle_stderr = work / "rattle.stderr"
    rattle_code = run_program(rattle_bin, prog_args, rattle_stdout, rattle_stderr)
    if rattle_code != 0:
        status["rattle"] = f"failed (exit {rattle_code})"
        notes.append(f"proved rattle harness exited {rattle_code}")
        exit_code = 1
    else:
        status["rattle"] = "passed"

    if status["rustc"] == "passed" and status["rattle"] == "passed":
        rustc_out = rustc_stdout.read_bytes()
        rattle_out = rattle_stdout.read_bytes()
        rustc_digest = sha256_bytes(rustc_out)
        rattle_digest = sha256_bytes(rattle_out)
        notes.append(f"rustc stdout sha256 `{rustc_digest}`")
        notes.append(f"rattle stdout sha256 `{rattle_digest}`")
        if rustc_out != rattle_out or rustc_digest != rattle_digest or rustc_code != rattle_code:
            status["parity"] = "diverged"
            notes.append("rustc and proved rattle stdout/digest differ")
            exit_code = 1
        else:
            status["parity"] = f"matched (`{rustc_digest}`)"
    else:
        status["parity"] = "not compared"

    return finish()


if __name__ == "__main__":
    raise SystemExit(main())
