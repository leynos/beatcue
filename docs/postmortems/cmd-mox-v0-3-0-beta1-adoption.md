# Postmortem: adopting CmdMox v0.3.0-beta1

## Summary

BeatCue moved its command-mocking dependency from `cmd-mox>=0.2` (locked at
0.2.0) to the published CmdMox **0.3.0b1** prerelease. CmdMox is the PATH-shim
boundary for the `ffprobe`, `ffmpeg`, and command-runner contract tests, and it
also backs the architecture fixture that checks domain code cannot import it.

The migration itself was small: 27 tests in three modules used CmdMox, all
through the `cmd_mox` fixture's automatic lifecycle, and only two source
changes were needed for 0.3 (`Invocation` imported from the public package and
`with_matching_args()` given literal strings and `Regex`). The plugin
registration moved to one root `tests/conftest.py`. One pre-existing test was
found to prove less than its name claimed, and mutation testing led to a
stronger assertion.

Performance moved in two directions. The 0.3 shim startup is slower per
invocation (median 109.5 ms to 140.8 ms in the final run on this host, agreeing
with upstream issue [#538](https://github.com/leynos/cmd-mox/issues/538)), but
0.2.0 paid about 0.5 s of teardown after an invocation, so the three CmdMox
modules run roughly twice as fast serially (20.44 s to 10.80 s) and the full
suite fell from 26.76 s to 17.46 s; under xdist the difference is small. CmdMox
expressed every BeatCue requirement without a workaround; the one gap (no
working directory on `Invocation`) is covered by an independent real-process
test and tracked upstream.

## Scope and verification of the release

| Check                       | Result                                                                                                                                                                                                                                  |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `cmd-mox==0.3.0b1` on PyPI  | Present; uploaded 2026-12-11T04:59Z; requires Python `>=3.12`.                                                                                                                                                                          |
| sdist digest                | `dd0df8ac02e60fe1f39240be195367b8d60a5b76407a102c64ef32c3f090f535`                                                                                                                                                                      |
| `py3-none-any` wheel digest | `1664ea3d03bf6ea39a6214dd9f3dd8fffedaff408b744c92b22e6de88c9783fc`                                                                                                                                                                      |
| `v0.3.0-beta1` tag          | Annotated tag `13cb0274cc9f9d82612daf09a2e3c012d2193427`, dereferenced commit `8eca9687054742ea6f33c22a45b05e8d8ad578cd`, resolved with `git ls-remote` independently of the vendoring tool                                             |
| Release attestations        | GitHub release carries a Sigstore bundle (`10742` bytes); `gh attestation verify` succeeded for both the wheel and the sdist                                                                                                            |
| Distribution vs tag         | Wheel and sdist `cmd_mox/` trees are byte-identical (170 files each); the checkout alone carries six `.ambr` snapshots and `unittests/data/replay_golden_v1.json`                                                                       |
| Vendored guides             | `docs/cmd-mox-users-guide.md` and `docs/cmd-mox-v0-3-0-migration-guide.md`, imported from that commit by `vendor_tagged_guides_cli.py` (agent-helper-scripts `797b32599308176a047ddacb00791fcd8581af3f`) and reproducible byte for byte |
| Plugin and public imports   | `pytest_plugins = ("cmd_mox.pytest_plugin",)` in `tests/conftest.py`; `CmdMox`, `Invocation`, and `Regex` imported from `cmd_mox`; no private module imports                                                                            |

Provenance and the exact vendoring invocation are in
[`docs/cmd-mox-adoption.md`](../cmd-mox-adoption.md). No unreleased checkout
was substituted for the published dependency.

## Documentation

### Were the guides sufficient?

Yes. The 0.3 users' guide (1683 lines) and the 0.2-to-0.3 migration guide (724
lines) were enough to perform the migration without reading upstream source for
any test change. The migration guide's "Impact at a glance" table mapped
directly onto BeatCue's usage, and sections 3 and 12 were the only ones that
applied.

Three passages cost time or would have caused silent mistakes:

1. **`with_env()` reads as a matcher but acts as an injector.** The guide's
   "Extra environment variables" section says "`with_env(mapping)` adds
   variables to the environment the double sees" and warns about conflicts,
   while the docstring says "Require environment variables". Reading both, the
   original environment-overlay test used
   `with_env({"BEATCUE_TOKEN": "s3cret"})` as if it asserted forwarding. It
   only compares a caller-provided value when one is present; when the caller
   supplies nothing, CmdMox injects the expected value into `Invocation.env`. A
   mutation that removed the adapter's environment overlay still passed under
   both versions. The test now asserts on `cmd_mox.journal[0].env`, which fails
   on that mutation. Raise
   [leynos/cmd-mox#596](https://github.com/leynos/cmd-mox/issues/596).
2. **The working directory is not observable on `Invocation`.** The guide's
   handler section and the `runs()` docstring state that `Invocation` carries
   no working directory and that handlers run in the test process. BeatCue's
   CmdMox test can only assert the adapter's recorded `outcome.cwd`; the
   independent real-process test
   `test_runner_runs_in_the_requested_working_directory` verifies the child's
   effective directory. Tracked as
   [leynos/cmd-mox#544](https://github.com/leynos/cmd-mox/issues/544).
3. **Public imports still appear through `cmd_mox.ipc`.** The users' guide
   imports `Invocation` from `cmd_mox.ipc`, and the migration guide says
   "imports through `cmd_mox.ipc` are unaffected". The package `__all__` exports
   `Invocation` and `Response` directly. This repository uses the public
   package imports; the overlap with
   [leynos/cmd-mox#415](https://github.com/leynos/cmd-mox/issues/415) (closed
   surface-shrink work) is worth re-checking upstream.

### Capabilities that were easy to find

- The plugin registration note (`pytest_plugins = ("cmd_mox.pytest_plugin",)`)
  is the first setup step, and the `cmd_mox` fixture's automatic replay and
  verify lifecycle was clear.
- The comparator list (`Any`, `Contains`, `IsA`, `Predicate`, `Regex`,
  `StartsWith`) is documented with exact-match strings, which made the ffmpeg
  atomic-write vector shorter and stricter.
- The failure tables and troubleshooting section explain what a verification
  failure means, and diagnostics mask secret-looking environment values
  (`'BEATCUE_TOKEN': '<redacted>'`).

### Where upstream source was needed

- To confirm that `with_env()` injects rather than matches, and that the shim
  records the environment it receives, the installed `response_policy.py` and
  an ad-hoc `CmdMox` session were used. The guide's wording was not enough.
- To understand why a direct `.venv/bin/python -m pytest` run failed on the
  system Python 3.12 but `make test` passed, the shim shebang and upstream
  issue #425 were inspected. The 0.3 guide does not yet say that a shim needs a
  working `python3` on the caller's `PATH`
  ([leynos/cmd-mox#535](https://github.com/leynos/cmd-mox/issues/535)).

### Documentation changes that would reduce friction

1. State in "Extra environment variables" that `with_env()` injects values and
   only rejects conflicting caller values, and show the journal as the way to
   assert what the caller actually supplied (#596).
2. Add one sentence to the getting-started section that the shim runs through
   `#!/usr/bin/env python3` and needs a compatible `python3` on `PATH` (#535);
   this repository added that note to its scripting standards and developers'
   guide.
3. Replace `from cmd_mox.ipc import Invocation` with
   `from cmd_mox import Invocation` in guide examples so adopters do not learn
   an internal module path.

## Performance

### Methodology

`docs/validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/bench_cmdmox.py` runs
against two worktrees on the same host: the baseline at
`794194ecbf267de828a202a772baaa1467f22ebc` with `cmd-mox 0.2.0`, and the
candidate branch with `cmd-mox 0.3.0b1`. Both use uv-managed CPython 3.15.2
(free-threading build), `cuprum 0.2.0b3`, `pytest 9.2.0`, and
`pytest-xdist 3.8.0`; the host is Rocky Linux 10.2 on Linux
6.12.0-211.62.1.el10_2.x86_64 with 24 logical CPUs and concurrent work from
other agents. Each run puts `.venv/bin` first on `PATH`, matching
`scripts/uv_gate.py`, so the shim shebang resolves the right interpreter.

Microbenchmarks alternate 0.2 and 0.3 for five rounds. The harness launches
every child through Cuprum 0.2.0b3 (`sh.make(...).run_sync` with an explicit
empty `StdinInput`), so each invocation measurement includes Cuprum's own
launch overhead, equally in both versions. Each round takes 20 controller
lifecycle samples (enter, stub, replay, verify, exit), 10 stub-shim invocations
through the `ffprobe` shim on `PATH`, 10 error-path invocations with exit
status 2, and 10 full controller cycles that include one invocation. Suite
timings alternate three rounds each of the three CmdMox test modules and the
full suite, serial and `-n auto`, via `python -m pytest` in each worktree. Raw
samples are committed verbatim in `microbenchmarks.jsonl`, `suite.jsonl`, and
`mutation-checks.jsonl`; the validation
[README](../validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/README.md)
lists fields and conventions.

The shared host is noisy. Across runs of the same harness on the same day the
success-path shim median for 0.2.0 ranged from 93.6 ms to 113.2 ms and for
0.3.0b1 from 141.4 ms to 174.2 ms; the direction of the change was stable. The
values below are from the committed run; differences smaller than the observed
spread should not be read as significant.

### Results

Per-sample timings in milliseconds from the committed run
(`microbenchmarks.jsonl`):

| Workload                                | Samples | 0.2.0 median (mean) | 0.3.0b1 median (mean) | Change              |
| --------------------------------------- | ------- | ------------------- | --------------------- | ------------------- |
| Controller lifecycle, no invocation     | 100     | 3.22 (3.13)         | 1.71 (2.08)           | −1.51 ms (−46.9%)   |
| Successful stub-shim invocation         | 50      | 109.53 (113.19)     | 140.84 (150.23)       | +31.31 ms (+28.6%)  |
| Error-path stub-shim invocation         | 50      | 93.35 (98.40)       | 139.16 (146.03)       | +45.82 ms (+49.1%)  |
| Full lifecycle including one invocation | 50      | 597.00 (607.06)     | 214.82 (217.85)       | −382.18 ms (−64.0%) |

The no-invocation lifecycle is milliseconds on both versions (0.2.0 is noisier
at this scale); the approximately 0.5 s cost appears only in the lifecycle that
includes an invocation and in pytest teardown.

Suite wall-clock seconds (`suite.jsonl`, three alternating rounds, ranges in
parentheses):

| Workload                        | 0.2.0 median (range) | 0.3.0b1 median (range) | Change |
| ------------------------------- | -------------------- | ---------------------- | ------ |
| Three CmdMox modules, serial    | 20.44 (20.34–20.94)  | 10.80 (10.17–10.84)    | −47.2% |
| Three CmdMox modules, `-n auto` | 6.80 (6.21–6.80)     | 6.83 (6.47–7.00)       | noise  |
| Full suite, serial              | 26.76 (26.69–27.21)  | 17.46 (15.36–17.59)    | −34.8% |
| Full suite, `-n auto`           | 8.53 (7.96–8.94)     | 8.55 (8.07–8.73)       | noise  |

Per-test durations explain the serial difference. In a separate
`pytest --durations=0` run, 27 CmdMox tests in 0.2.0 each spent about 0.48 s in
teardown (roughly 13 s total), while the same tests in 0.3.0b1 spent about 0.08
s each (about 2 s). In 0.2.0, `IPCServer._create_backend()` sets
`server.timeout` but calls `serve_forever()` without a poll interval, whereas
0.3.0b1 passes `self.accept_timeout` explicitly; the exact trigger is not
isolated, because an empty lifecycle does not show the wait, but the
invocation-cycle and pytest teardown measurements agree on the cost. The
per-invocation cost is the #538 shim startup regression; the teardown saving
outweighs it for suites with many short-lived CmdMox tests such as BeatCue's.

Peak child RSS from `suite.jsonl` is a cumulative `RUSAGE_CHILDREN` high-water
mark, not per-version memory; in the final run it was 80 MiB or more for the
target modules and the full suite, and is not attributable to CmdMox.

### Flake rate and limitations

- Linux only. macOS and Windows were not measured; the 0.3 release notes
  describe Unix-domain-socket and named-pipe transports and no
  platform-specific code changed in BeatCue.
- No repeated-run flake-rate measurement beyond the three suite rounds and the
  earlier runs, all green; a dedicated N-repeat flake study was not run.
- `python -m pytest -n auto` was run directly in the worktrees, which uses all
  available workers; CI's `make test` timing was not measured.
- One host, one Python build, and background load from other agents. Raw
  samples are kept so aggregates can be recomputed.

## API flexibility

| Requirement                                   | CmdMox capability used                                                  |
| --------------------------------------------- | ----------------------------------------------------------------------- |
| Exact `ffprobe`/`ffmpeg` argument vectors     | `mock(...).with_args(...)`                                              |
| One dynamic temporary path argument           | `with_matching_args(..., Regex(r"\.wav$"))`                             |
| Handler that writes files and returns a tuple | `runs(handler)` receiving `Invocation`                                  |
| Canned stdout/stderr and non-zero exits       | `returns(stdout=..., stderr=..., exit_code=...)`                        |
| Stdin forwarding assertion                    | `with_stdin("payload")`                                                 |
| Observable environment capture                | `cmd_mox.journal[0].env`                                                |
| Missing binary                                | `monkeypatch.setenv("PATH", ...)` outside CmdMox (no shim installed)    |
| Working-directory proof                       | Adapter `outcome.cwd` via CmdMox plus real-process test (upstream #544) |
| Architecture boundary check                   | Hecate fixture importing `cmd_mox`, independent of the mocking API      |

No test needed a private API or a downstream reimplementation. The one place
the test had to step outside the double configuration was environment
observation: `with_env()` cannot express "the caller supplied this value"
(#596), so the test reads `journal[0].env`, a documented public surface.

## API ergonomics

Positive findings:

- `with_matching_args()` with literal strings and `Regex` is shorter and
  produces clearer diagnostics than per-argument lambdas. The mutation that
  changed `-f wav` to `-f s16le` now reports `arg[12]='s16le' != 'wav'` instead
  of `arg[12]='s16le' failed <function ...<lambda>>`.
- Masking sensitive-looking environment values in diagnostics
  (`'BEATCUE_TOKEN': '<redacted>'`) is a useful default for a repository that
  records environment keys but never values.
- The automatic fixture lifecycle keeps tests concise: every CmdMox test in
  BeatCue only declares its double and calls the production code.

Friction:

- `with_env()` naming and description read like an assertion, but the
  mechanism injects and conflicts (#596). This is the kind of surprise that
  makes a test look strong while it proves nothing.
- No working directory on `Invocation` (#544) forces a second, real-process
  test for the cwd contract; that test is worth having anyway, but the CmdMox
  test cannot independently corroborate it.
- The 0.3 shim's `#!/usr/bin/env python3` shebang and module shadowing mean a
  test process started with a different interpreter first on `PATH` fails at
  shim startup (#425), which is surprising because the fixture itself starts
  successfully and the error appears as a shim exit status 1.
- `fail_fast` mode rejects literal argument and stdin mismatches but leaves
  environment constraints to verification; BeatCue did not need it, but it is
  worth knowing when diagnosing a mismatch.

### Before and after

Before (0.2.0, per-module plugin, private-looking import, verbose matchers):

```python
from cmd_mox.ipc import Invocation

pytest_plugins = ["cmd_mox.pytest_plugin"]


cmd_mox.mock("ffprobe").with_env({"BEATCUE_TOKEN": "s3cret"}).returns(stdout="ok")

cmd_mox.mock("ffmpeg").with_matching_args(
    *([lambda a: a == "-nostdin"]),
    # ... eleven more per-argument lambdas ...
    lambda a: a.endswith(".wav"),
).runs(_write_temporary)
```

After (0.3.0b1, single root plugin, public imports, `Regex`, journal witness):

```python
from cmd_mox import Invocation, Regex

# tests/conftest.py
pytest_plugins = ("cmd_mox.pytest_plugin",)


cmd_mox.mock("ffprobe").returns(stdout="ok")
# ...
assert cmd_mox.journal[0].env["BEATCUE_TOKEN"] == overlay["BEATCUE_TOKEN"]

cmd_mox.mock("ffmpeg").with_matching_args(
    "-nostdin",
    "-v",
    "error",
    "-n",
    "-i",
    str(source),
    "-vn",
    "-ac",
    str(TARGET_CHANNELS),
    "-ar",
    str(TARGET_SAMPLE_RATE_HZ),
    "-f",
    "wav",
    Regex(r"\.wav$"),
).runs(_write_temporary)
```

## Engineering outcomes

### Correctness and behavioural equivalence

Mutation checks
(`docs/validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/mutation-checks.jsonl`)
ran each selected test unmodified as a control (all controls passed) and
applied nine deliberate defects to scratch copies of both worktrees:

| Mutant                        | Defect                                           | 0.2.0 baseline   | 0.3.0b1 upgraded |
| ----------------------------- | ------------------------------------------------ | ---------------- | ---------------- |
| `argv_dropped`                | replace the first argv element with `--bogus`    | detected         | detected         |
| `environment_overlay_dropped` | pass `env={}` to `ExecutionContext`              | **not detected** | detected         |
| `stdin_dropped`               | pass empty stdin                                 | detected         | detected         |
| `exit_code_forced_zero`       | record exit code 0                               | detected         | detected         |
| `ffprobe_vector_changed`      | `-print_format default`                          | detected         | detected         |
| `ffprobe_parses_stderr`       | parse `stdout + stderr`                          | detected         | detected         |
| `ffmpeg_vector_changed`       | `-f s16le` instead of `wav`                      | detected         | detected         |
| `expectation_vector_changed`  | expect `-show_streams` instead of `-show_format` | detected         | detected         |
| `double_name_changed`         | mock `ffprobe-other` instead of `ffprobe`        | detected         | detected         |

Every defect that the old suite detected is still detected under 0.3.0b1; the
one it missed because of `with_env()` is now detected. Verification failures
are reported by CmdMox as `UnexpectedCommandError` (arguments, env, stdin) and
`UnfulfilledExpectationError` (missing call/double), and the test's own
assertions catch exit-code and parse changes.

Gates run for the change: `make check-fmt`, `make lint` (interrogate, Ruff,
Pylint, Hecate, spelling, Skylos), `make typecheck`, `make test`,
`make markdownlint`, and `make nixie`. The direct `python -m pytest` invocation
used for benchmarking needs `.venv/bin` first on `PATH`; `make test` already
does this through `scripts/uv_gate.py`.

### Code changes

Excluding generated docs, the lockfile, and validation evidence, the change is
small:

| Area                             | Added | Removed |
| -------------------------------- | ----- | ------- |
| CmdMox tests and conftest        | 40    | 26      |
| `pyproject.toml` and wiring test | 10    | 3       |
| Production package (`beatcue/`)  | 0     | 0       |

The CmdMox tests grew by 14 net lines: the three per-module `pytest_plugins`
lines and the verbose lambda vector were removed, while the environment test
gained a journal assertion and its parent-variable isolation, and the
real-tools skip marker moved from the module to the individual tests so the CI
guard still runs. No local wrapper, monkeypatch of `cmd_mox`, or private-API
import exists; no duplicated mechanism was introduced. The Hecate
infrastructure prefix `cmd_mox` remains, as does the architecture fixture that
imports `cmd_mox` to trigger the boundary rule.

### Migration effort and difficulties

One working session. The migration guide answered every change; the only
difficulty was discovering the `with_env()` injection semantics and the
`.venv/bin` `PATH` requirement for direct pytest runs (both recorded above and
in the scripting standards). The optional `cmd_mox.ipc` to `cmd_mox` import
cleanup was a one-line change.

### Retained debt and limitations

- The CmdMox tests cannot assert the child's working directory; the
  real-process test carries that verification until #544 lands.
- The environment-overlay assertion reads `journal[0].env`, which couples the
  test to `Invocation.env` being complete; it is public API, but if #596 adds a
  strict matcher the test can move to it.
- The real-process tests skip when `ffprobe`/`ffmpeg` are absent locally; the
  unmarked availability check fails in CI when the tools are missing. A review
  caught that the module-wide skip marker had also skipped that guard before
  the marker was moved to the individual tests.
- Performance evidence is Linux-only and was not captured under CI's exact
  `make test` invocation.

## Upstream recommendations

Existing upstream issues relevant to this adoption were checked before
proposing anything; where a finding already has an issue it is linked rather
than duplicated.

### 1. Defect: shim startup is ~30–60% slower in 0.3.0b1 ([#538])

- **Observed problem:** success-path stub-shim invocation median rose from
  109.5 ms to 140.8 ms in the final Cuprum-launched run on this host; earlier
  direct-launch runs measured 107.7 ms to 164.1 ms, 95.9 ms to 146.3 ms, 96.3
  ms to 153.1 ms, and 111.2 ms to 145.3 ms. The error path rose from 93.4 ms to
  139.2 ms in the final run and from 112.1 ms to 181.2 ms in an earlier one.
- **Affected boundary:** shim startup and import graph (`cmd_mox/shim.py`,
  `cmd_mox/__init__.py`).
- **Minimal reproduction:** the `shim_ms` workload in
  `bench_cmdmox.py`; a single
  `subprocess.run([shutil.which("ffprobe"), "-version"])` inside a stub session.
- **Impact:** moderate; suites that mock many short commands pay it per
  invocation, though BeatCue's teardown saving outweighs it.
- **Suggested direction:** already tracked in
  [leynos/cmd-mox#538](https://github.com/leynos/cmd-mox/issues/538).

### 2. Defect: shim bootstrap breaks under Python 3.12 on `PATH` ([#425], [#535])

- **Observed problem:** `.venv/bin/python -m pytest` with `/usr/bin/python3`
  (3.12) before the venv on `PATH` fails every shim with
  `AttributeError: module 'platform' has no attribute 'system'`; the shim exits
  1 and the journal records no invocation. Passing `.venv/bin` first, as
  `uv_gate.py` does, avoids it.
- **Affected boundary:** `_shim_bootstrap.py`, `cmd_mox/platform.py` name
  collision, and the docs for `PATH`.
- **Minimal reproduction:** run a `cmd_mox` stub test with
  `PATH=/usr/bin:/bin` on a Python 3.12+ system whose `python3` is 3.12.
- **Impact:** moderate for adopters invoking pytest through an absolute
  interpreter path; the guide does not mention it.
- **Suggested direction:** tracked in
  [leynos/cmd-mox#425](https://github.com/leynos/cmd-mox/issues/425) and
  [leynos/cmd-mox#535](https://github.com/leynos/cmd-mox/issues/535); a
  getting-started note on `python3` on `PATH` would help immediately.

### 3. Documentation/API ambiguity: `with_env()` injects rather than verifies ([#596])

- **Observed problem:** `mock(...).with_env({"TOKEN": "secret"})` matched a
  call whose environment lacked `TOKEN` and injected the value into the
  recorded invocation; the guide and docstring read as if it asserted the
  caller supplied the value. BeatCue's environment-overlay test passed a
  mutation that removed the overlay.
- **Affected boundary:** `cmd_mox.response_policy.apply_expectation_env`,
  `CommandDouble.with_env` docstring, users' guide "Extra environment
  variables".
- **Minimal reproduction:** in the new issue body, running `ffprobe` with an
  environment lacking `BEATCUE_TOKEN` and asserting `journal[0].env` shows the
  injected value and a passing verification.
- **Practical impact:** masked test coverage; medium for any adopter that
  interprets `with_env` as a matcher.
- **Proposed direction:** clarify the guide and docstring (injection, conflict
  only), and consider an opt-in strict matcher; raised as
  [leynos/cmd-mox#596](https://github.com/leynos/cmd-mox/issues/596).

### 4. Feature proposal: record the invoked working directory ([#544])

- **Observed problem:** `Invocation` has no `cwd` field, so CmdMox cannot
  assert where a command ran; the docs say to pass it separately.
- **Affected boundary:** shim capture and `Invocation`; already tracked.
- **Practical impact:** low to medium; BeatCue covers cwd with a real-process
  test.
- **Suggested direction:** tracked in
  [leynos/cmd-mox#544](https://github.com/leynos/cmd-mox/issues/544).

### 5. Documentation: public import examples through `cmd_mox.ipc`

- **Observed problem:** guide examples import `Invocation` from
  `cmd_mox.ipc` although `cmd_mox.__all__` exports it; the migration guide
  points readers at `cmd_mox.ipc`. Related to the closed surface work in
  [#415](https://github.com/leynos/cmd-mox/issues/415).
- **Affected boundary:** users' guide and migration guide examples.
- **Practical impact:** low; adopters may pin to internal modules
  unnecessarily.
- **Proposed direction:** switch examples to `from cmd_mox import Invocation`
  in the next docs pass; no new issue raised because #415 and #536/#537 cover
  the same documentation audit area.

### 6. Performance investigation: 0.2.0 teardown wait

- **Observed problem:** pytest teardown after a CmdMox invocation took about
  0.49 s per test in 0.2.0 and about 0.08 s in 0.3.0b1, and the measured
  invocation-plus-lifecycle cycle fell from a 597 ms median to 215 ms. Source
  inspection shows 0.2.0 assigned `server.timeout = self.accept_timeout` and
  called `serve_forever()` with no argument, while 0.3.0b1 passes
  `self.accept_timeout` as the poll interval and its code comment notes that
  the timeout attribute never reached the loop's `select` call. That is the
  plausible explanation, but the trigger was not isolated experimentally, so it
  is recorded as an observed improvement correlated with the 0.3.0b1 change,
  not as a confirmed causal fix. Every 0.2.0 teardown after an invocation also
  logged an `IPC received malformed JSON` error; 0.3.0b1 logs a less noisy
  error and no longer emits the traceback. No upstream issue is needed; 0.3.0b1
  already contains the change.
