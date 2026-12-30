# CmdMox adoption record

This document records how BeatCue adopted CmdMox **0.3.0b1**, the release
provenance, the vendored guides, the usage inventory, and the migration
assessment. Repository-owned guidance about how BeatCue *uses* CmdMox lives in
[scripting standards](scripting-standards.md), the
[developers' guide](developers-guide.md), and the
[technical design](beatcue-technical-design.md). Findings and measurements are
in the [adoption postmortem](postmortems/cmd-mox-v0-3-0-beta1-adoption.md).

## Provenance

- **Upstream:** <https://github.com/leynos/cmd-mox>
- **Release tag:** `v0.3.0-beta1`
- **Tag commit:** `8eca9687054742ea6f33c22a45b05e8d8ad578cd` (subject "Audit
  and test the user-facing docs for 0.3.0 (#392)", 2026-12-11T04:58:08Z)
- **PyPI distribution:** `cmd-mox==0.3.0b1`, uploaded 2026-12-11, requires
  Python `>=3.12`.
  - sdist: `cmd_mox-0.3.0b1.tar.gz`,
    `sha256:dd0df8ac02e60fe1f39240be195367b8d60a5b76407a102c64ef32c3f090f535`
  - `py3-none-any` wheel: `cmd_mox-0.3.0b1-py3-none-any.whl`,
    `sha256:1664ea3d03bf6ea39a6214dd9f3dd8fffedaff408b744c92b22e6de88c9783fc`
- **GitHub release:** published 2026-12-11T05:00:10Z as a prerelease, carrying
  the wheel, the sdist, and a Sigstore attestation bundle (`10742` bytes).
  `gh attestation verify` succeeded for both the wheel and the sdist.
- **Tag resolution:** `git ls-remote` on `refs/tags/v0.3.0-beta1` returned the
  annotated tag object `13cb0274cc9f9d82612daf09a2e3c012d2193427`; its
  dereferenced (`^{}`) commit is the tag commit above. The checkout at that
  commit reports `git describe --tags --exact-match` as `v0.3.0-beta1`.
- **Distribution vs tag:** the wheel's `cmd_mox/` tree and the sdist's
  `cmd_mox/` tree are byte-identical (170 files each, no differing hashes). The
  tagged checkout carries seven extra test-support files under `cmd_mox/` (six
  `.ambr` snapshots and `unittests/data/replay_golden_v1.json`) that the sdist
  and wheel do not ship; no shared file differs.

No unreleased checkout was substituted for the published dependency.

## Baseline

The implementation baseline is repository commit
`794194ecbf267de828a202a772baaa1467f22ebc` on branch
`issue-156-adopt-cmdmox-v0-3-0-beta1`, immediately after
`Remove 1 stale Skylos exception (#165)`. At that commit:

- `pyproject.toml` declared `cmd-mox>=0.2` in `[dependency-groups].dev`, and
  `uv.lock` locked `cmd-mox` `0.2.0`.
- `requires-python` is `>=3.14`.
- CmdMox was used by 27 tests in three modules (see the inventory below), not
  only by the architecture checker as an earlier survey at `c59bd5e` suggested.
  The contract tests were added in commit `06ceb6c`, after that survey.
- The virtualenv used CPython 3.15.2 (free-threading build), `cuprum 0.2.0b3`,
  `pytest 9.2.0`, `pytest-xdist 3.8.0`, and `cmd-mox 0.2.0`.
- Baseline target-module run: 42 tests passed; full suite: 170 tests passed.

## Vendored guides

Both guides are imported verbatim from the tag commit by
`scripts/vendor_tagged_guides_cli.py` (tool version `0.0.0`) from
[agent-helper-scripts](https://github.com/leynos/agent-helper-scripts) at commit
`797b32599308176a047ddacb00791fcd8581af3f`.

| Upstream source                  | Local file                               | SHA-256                                                            |
| -------------------------------- | ---------------------------------------- | ------------------------------------------------------------------ |
| `docs/users-guide.md`            | `docs/cmd-mox-users-guide.md`            | `9028f06dab8f3fd256bbfb58011705fa3ea0fb94b6e4f354ed22905ad4fa7416` |
| `docs/v0-3-0-migration-guide.md` | `docs/cmd-mox-v0-3-0-migration-guide.md` | `c85f695dc31c91ccb20c82fee6f15dde3063078181f146b887c318ea77d1c894` |

Invocation, run from the repository root with the upstream checkout at the
verified tag commit:

```sh
uv run --script <agent-helper-scripts>/scripts/vendor_tagged_guides_cli.py \
    --tag v0.3.0-beta1 \
    --repository leynos/cmd-mox \
    --source <cmd-mox-checkout>/docs \
    --output docs \
    --map users-guide.md=cmd-mox-users-guide.md \
    --map v0-3-0-migration-guide.md=cmd-mox-v0-3-0-migration-guide.md
```

The generator inserts the provenance note below each title, converts
upstream-relative links to absolute revision-pinned URLs, turns links between
the two vendored guides into local links, preserves code fences, inline code,
footnotes, and HTML comments, and adds bounded MD013 exemptions. Re-run the
same command against a newer tag to refresh; do not edit the generated files by
hand.

Reproducibility was verified by running the same command twice more into
scratch directories and diffing: both files are byte-for-byte identical to the
committed copies. The two generated guides are listed in
`[tool.ruff] extend-exclude` in `pyproject.toml`, because Ruff formats Python
code fences in Markdown and would otherwise rewrite upstream example code;
mdtablefix and markdownlint still check the guides.

## Usage inventory and migration assessment

All CmdMox use is in three test modules and one architecture fixture. The
production package does not import `cmd_mox`.

| Location                                              | Tests using CmdMox | Controller management             | Doubles and features                                                           |
| ----------------------------------------------------- | ------------------ | --------------------------------- | ------------------------------------------------------------------------------ |
| `tests/test_commands_cuprum.py`                       | 5                  | `cmd_mox` fixture, auto lifecycle | mocks with `with_args`, `with_stdin`, `returns`, journal                       |
| `tests/test_media_ffprobe.py`                         | 12                 | `cmd_mox` fixture, auto lifecycle | mocks with `with_args` and `returns` (canned stdout, stderr, exit codes)       |
| `tests/test_media_ffmpeg_audio.py`                    | 10                 | `cmd_mox` fixture, auto lifecycle | mocks with `with_args`, `with_matching_args`, `returns`, `runs` handlers       |
| `tests/fixtures/architecture/domain_imports_cmd_mox/` | n/a                | none                              | imports `cmd_mox` in a domain fixture only to trigger the Hecate boundary rule |

No test uses spies, stubs, passthrough, ordering toggles,
`auto_lifecycle=False`, record/replay fixtures, manual lifecycle calls, or
diagnostic-text assertions. All tests use pytest-xdist-compatible fixture
lifecycle; no test relies on fixed shim paths or POSIX-only behaviour directly.

Each migration-guide section was checked against the inventory:

| Migration section             | Verdict             | Notes                                                                                              |
| ----------------------------- | ------------------- | -------------------------------------------------------------------------------------------------- |
| 1 Python 3.12                 | Not applicable      | `requires-python >=3.14`.                                                                          |
| 2 One argument expectation    | Not applicable      | Every double configures one argument expectation.                                                  |
| 3 `with_matching_args`        | Applied             | The ffmpeg atomic-write test's per-argument lambdas became literal strings and `Regex(r"\.wav$")`. |
| 4 Counts and spies            | Not applicable      | No `times()` or spy count configuration.                                                           |
| 5 Ordering toggles            | Not applicable      | No ordering configuration.                                                                         |
| 6 `CommandDouble` class       | Not applicable      | No ad hoc attributes, weak references, or caught spy misuse.                                       |
| 7 Handler environment         | Not applicable      | No handler reads `os.environ` or `with_env()` values.                                              |
| 8 Standard input              | Reviewed, no change | The adapter always supplies `StdinInput(text=...)`, so shims never wait on inherited stdin.        |
| 9 IPC payloads                | Not applicable      | No code builds or parses IPC payloads.                                                             |
| 10 Passthrough handler errors | Not applicable      | No custom IPC servers or passthrough handlers.                                                     |
| 11 Diagnostic text            | Not applicable      | No test asserts on CmdMox error text.                                                              |
| 12 Moved internal names       | Applied             | `Invocation` is imported from `cmd_mox`, not `cmd_mox.ipc`; no private modules are imported.       |
| 13 IPC limits                 | Not applicable      | Payloads are small and one shim is open at a time per test.                                        |
| 14 `create_shims`             | Not applicable      | No direct shim creation.                                                                           |
| 15 Platform override          | Not applicable      | No `CMD_MOX_PLATFORM_OVERRIDE` or `platform=` use.                                                 |
| 16–20 Record mode             | Not applicable      | No record/replay fixtures or `RecordingSession` use.                                               |

The `with_env()` call in the original environment-overlay test was removed: in
CmdMox 0.3, `with_env()` injects variables into the invocation and rejects
conflicting caller values, rather than asserting the caller supplied them. The
test now observes the shim-captured environment in `cmd_mox.journal[0].env`,
which also makes it detect a dropped overlay. Upstream issue
[leynos/cmd-mox#596](https://github.com/leynos/cmd-mox/issues/596) records the
wording ambiguity.

## External commands: coverage classification

| Command or site                                                 | Classification                           | Justification                                                                                                                           |
| --------------------------------------------------------------- | ---------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `ffprobe` in `FfprobeMediaProbe`                                | Covered by CmdMox                        | Exact argument vector, stdout/stderr handling, non-zero exits, malformed and invalid JSON, missing binary.                              |
| `ffmpeg` audio extraction in `FfmpegAudioExtractor`             | Covered by CmdMox                        | Exact vector for byte and file routes, atomic temp-file write, partial-file cleanup, non-zero exits, missing binary.                    |
| `CuprumCommandRunner` contract                                  | Covered by CmdMox                        | Argument vector, environment overlay, stdin, working-directory recording, non-zero exit as outcome; real-process timeout and byte runs. |
| `tests/test_media_real_process.py`                              | Deliberately real process                | Independent check that real `ffprobe`/`ffmpeg` behaviour matches the contract; bypasses CmdMox to avoid circular verification.          |
| `test_timeout_terminates_the_child_and_reports_partial_output`  | Deliberately real process                | Verifies OS process termination and partial output, which a shim cannot exercise.                                                       |
| `test_run_bytes_returns_the_child_bytes`                        | Deliberately real process                | Verifies byte-exact capture from a real child; this lives in `test_commands_cuprum.py` but is marked `@requires_real_media_tools`.      |
| `tests/conftest.py` fixture `_generate`                         | Deliberately real process                | Generates small media fixtures with fixed argv; the fixture data must be real for real-process tests.                                   |
| `tests/test_pylint_tier_contract.py`                            | Deliberately real process                | Runs `make`/Pylint to test the real lint tier configuration.                                                                            |
| `tests/test_uv_gate_wiring.py`                                  | Deliberately real process                | Invokes `make -nB`/`-qp` to inspect Make targets.                                                                                       |
| `scripts/bench_cuprum.py`                                       | Deliberately real process                | Benchmarks real Cuprum/subprocess execution; mocking it would defeat its purpose.                                                       |
| `scripts/uv_gate.py`                                            | Deliberately real process, vendored      | Byte-for-byte vendored process wrapper; out of scope and not edited.                                                                    |
| `beatcue/adapters/outbound/commands_cuprum.py` process launches | Covered by CmdMox and real-process tests | The two Cuprum calls (`run_sync`, `run_bytes_sync`) are exercised by the adapter contract tests and the real-process tests above.       |

## Verification evidence

- `docs/validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/bench_cmdmox.py`
  is the benchmark harness; `microbenchmarks.jsonl` and `suite.jsonl` hold the
  raw interleaved results for 0.2.0 and 0.3.0b1.
- Mutation checks ran nine deliberate defects against both versions; every
  previously detected defect still fails the upgraded suite. The results are
  summarized in the [postmortem](postmortems/cmd-mox-v0-3-0-beta1-adoption.md).
- See the [postmortem](postmortems/cmd-mox-v0-3-0-beta1-adoption.md) for the
  performance analysis, documentation assessment, API findings, and upstream
  recommendations.

## Where this document sits in the documentation set

The two `cmd-mox-*.md` files are imported upstream text and are indexed from
[documentation contents](contents.md). This record is repository-owned. Usage
rules live in [scripting standards](scripting-standards.md) and the
[developers' guide](developers-guide.md); design decisions live in the
[technical design](beatcue-technical-design.md).
