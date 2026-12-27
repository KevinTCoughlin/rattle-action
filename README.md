# dual-build-rattle

Reusable GitHub Action and workflow that compile the same Rust-dialect crate with `rustc`/`cargo` and with **proved** `rattle`, then fail if the harness stdout digests diverge.

This fills a CI gap around [anthropics/rattle](https://github.com/anthropics/rattle): upstream ships source only, and a cold bootstrap takes hours. The action installs the unofficial Linux x86-64 prebuilt that was published as `mikamika06/rattleup` (`rattle-3237c1496`, compiler SHA-256 `f33002fb…`). That repository is gone, so the action downloads a byte-identical, checksum-pinned copy from [this repository's releases](https://github.com/KevinTCoughlin/rattle-action/releases/tag/rattleup-rattle-3237c1496). The build reuses recorded standard-library proofs. It does not bootstrap the compiler, and it never falls back to `rattle-run --unproved`.

Rattle itself is x86-64 Linux with AVX2. These workflows run on `ubuntu-24.04` only.

## What the action checks

1. Builds and runs the harness with `cargo` / `rustc`.
2. Builds and runs the same dialect source with `rattle-run --proved`.
3. Fails on `proved = False`, a missing theorem, unexpected `.axioms`, or constructs outside Rattle's dialect (`union`, `static mut`, `include_bytes!`, and similar).
4. Compares harness stdout and SHA-256 digests.
5. Writes a Step Summary with rustc status, proved rattle status, axiom count, and digest parity.

Contracted `.rt` sources are the canonical program. The rustc side compiles a generated view that strips `#![dialect(Rust)]`, `requires` / `ensures`, `ghost`, `prove!`, and related attributes. A crate that is already plain `.rs` with a `Cargo.toml` is built by cargo directly.

## Composite action

```yaml
jobs:
  dual-build:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
      - uses: KevinTCoughlin/rattle-action@v1
        with:
          crate: path/to/dialect-crate
```

Pin a tag or commit you trust.

Optional inputs:

| Input | Default | Meaning |
| --- | --- | --- |
| `crate` | required | Dialect crate with `src/main.rt` or `src/main.rs` |
| `harness` | empty | Source file copied in as the entry point for both compilers |
| `args` | empty | Arguments passed to both binaries |
| `axioms` | empty | Allowlist; any other axiom fails the job |
| `rustc-crate` | empty | Separate Cargo crate for rustc; leave empty to use the same dialect source |
| `working-directory` | `.` | Base directory for the paths above |

## Reusable workflow

```yaml
jobs:
  dual-build:
    uses: KevinTCoughlin/rattle-action/.github/workflows/dual-build.yml@v1
    with:
      crate: path/to/dialect-crate
```

The reusable workflow checks out the caller, checks out this action at the workflow SHA, and runs the composite action on `ubuntu-24.04`.

## Example crate

[`examples/int-codec`](examples/int-codec) is a zigzag varint codec with real AnTT contracts and a harness that prints a stable digest.

```bash
# Local Linux x86-64, after the toolchain is installed:
export RATTLE_HOME="$HOME/.rattle"
CRATE=examples/int-codec bash scripts/dual-build.sh
```

Install the prebuilt toolchain with:

```bash
bash scripts/install-rattle.sh
```

## Self-test fixtures

| Fixture | Expected result |
| --- | --- |
| `examples/int-codec` | pass, matching digest |
| `fixtures/dialect-violation` | fail (`union`) |
| `fixtures/output-mismatch` | fail (rustc crate prints a different token) |
| `fixtures/unproved-fallback` | fail (`proved = False`) |
| `fixtures/unproved-proof` | fail (false `ensures`; no unproved fallback) |

## Limits

- Linux x86-64 with AVX2 only.
- The rattleup archive is unofficial and is not affiliated with Anthropic.
- Proved mode covers one crate against the prebuilt standard library, matching `rattle-run --proved`. Multi-crate Bazel graphs are out of scope.
- rustc does not check AnTT contracts; parity only shows that the erased program computes the same harness output.
