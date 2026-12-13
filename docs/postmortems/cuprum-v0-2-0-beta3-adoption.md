# Postmortem: adopting Cuprum v0.2.0-beta3

## Summary

BeatCue adopted the published Cuprum **0.2.0b3** prerelease as its only
external-command abstraction. Before this change Cuprum was declared in the
`core` extra but locked at 0.1.0 and never imported, so this was a greenfield
integration rather than a migration of calling code.

The integration is complete for the roadmap items that need it: the
`CommandRunner` port, its Cuprum adapter, an `ffprobe` media-probe adapter and
an `ffmpeg` audio-extraction adapter, wired by a composition root and covered
by both CmdMox contract tests and independent real-process tests.

Cuprum expressed every requirement BeatCue had without a workaround, with one
important behavioural trap (inherited stdin) that cost the most debugging time
and is now documented in the adapter and the developers' guide. Measured
overhead relative to a plain-`subprocess` reference is small for probing,
within noise for audio extraction, and about 0.4 s of extra teardown on a
cancelled run. Memory is the notable finding: piped audio delivery raised the
parent's peak resident memory by roughly 100 MiB on a ten-minute clip, which is
why the audio adapter prefers file-backed delivery.

## Scope and verification of the release

| Check                       | Result                                                                                                                                                         |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `cuprum==0.2.0b3` on PyPI   | Present; uploaded 2026-12-13T11:11Z.                                                                                                                           |
| sdist digest                | `6fd58a9d70ec2c946d10a402fa9ff525056e503a908dbcb7cb4e2ec9cae28241`                                                                                             |
| `py3-none-any` wheel digest | `a0381eafe0a9708cff0fda26df55e0960d192320d64fc73fd10c2984b9b6ea79`                                                                                             |
| `v0.2.0-beta3` tag          | `2d1b6e25303c8357caf5e7d1d271c7e9641fbcc1`, resolved with `git ls-remote` independently of the vendoring tool                                                  |
| Distribution vs tag         | The sdist `cuprum/` tree and `pyproject.toml.orig` are identical to the tagged checkout; the checkout alone carries `unittests/` and two Rust formatting files |
| Vendored guides             | `docs/cuprum-users-guide.md` and `docs/cuprum-v0-2-0-migration-guide.md`, imported from that commit by `vendor_tagged_guides_cli.py`                           |

Provenance and the exact vendoring invocation are in `docs/cuprum-adoption.md`.
No unreleased checkout was substituted for the published dependency.

## Documentation

### Were the guides sufficient?

Yes, with one caveat. The users' guide is unusually complete for a prerelease:
it names the exact failure taxonomy (catalogue miss, allowlist rejection,
missing executable, timeout, non-zero exit), shows the expected `assert`-based
examples, and separates single commands, pipelines, and owned handles clearly.
The migration guide's "Upgrading from 0.2.0-beta2" section was the right entry
point even though BeatCue had no 0.2.0 calling code, because it names the beta3
changes that affect new code (typed `CapturedResult`, `require_captured()`,
bounded line observation).

The caveat is the stdin behaviour. `SafeCmd.run_sync()` with no `stdin=`
inherits the parent's standard input. A tool that reads stdin then blocks until
its deadline. The guide documents `stdin=StdinInput(...)` and `StdinStream`,
but it does not state plainly that the default is "inherit", nor warn that a
child which reads stdin will hang. This was the single largest source of
confusion in this integration, and it interacted badly with the test tooling
(see below).

### Capabilities that were easy to find

- `Program`, `ProgramCatalogue`, `scoped`, `sh.make` — the four-step "declare,
  approve, build, run" model is discoverable from the guide's first section.
- `ExecutionContext(cwd=..., env=...)` and `run_sync(timeout=...)` — the split
  between build-time and run-time settings is documented and enforced with
  `TypeError`, which is better than silently rendering `cwd=` as `--cwd=`.
- `run_bytes_sync()` — byte-exact capture for PCM audio was exactly what the
  design needed and needed no workaround.
- The failure table (Table 2 in the guide) mapped one-to-one onto BeatCue's
  required failure behaviour.

### Where upstream source was needed

- To confirm that `run_sync()` creates and owns its own event loop (so the
  adapter must not be called from a coroutine), the guide's prose was
  sufficient, but the exact exception name (`RunningEventLoopError`) had to be
  read from the package.
- To design the CmdMox integration, the adapter's author had to read CmdMox's
  shim source, not Cuprum's, to discover that the shim reads stdin to report
  its invocation. That is a CmdMox documentation gap more than a Cuprum one,
  but it is triggered by Cuprum's stdin default.

### Documentation changes that would reduce friction

1. State the stdin default explicitly on the `run_sync()` / `run()` reference:
   "with no `stdin=`, the child inherits the parent's standard input." Pair it
   with the consequence: a child that reads stdin blocks until the deadline.
2. Add a short "using Cuprum under a command-mocking library" note, even if it
   only says that mocks which read stdin need an explicit source.
3. In the 0.2.0 migration guide's beta2 section, make the `CapturedResult` vs
   `CommandResult` distinction more prominent. It matters for any adapter that
   funnels both into one return type, as BeatCue's does.

## Performance

### Methodology

`scripts/bench_cuprum.py` compares Cuprum against a small, independent
`subprocess.run(..., timeout=..., capture_output=True)` reference on the same
ten-minute reference clip, generated by `scripts/make_reference_clip.sh`. Each
workload runs 20 times; the harness reports mean, median, minimum, maximum,
standard deviation **and the raw per-run milliseconds** (`samples_ms` in its
JSON output). The raw output of the run that produced the tables below is
committed verbatim as
[`cuprum-v0-2-0-beta3-benchmark-raw.jsonl`](cuprum-v0-2-0-beta3-benchmark-raw.jsonl),
so every aggregate here can be recomputed from it. Environment: 24-core Linux,
Python 3.15.2 free-threading build, ffmpeg 7.1.5.

### Results

`ffprobe -of json` startup latency, milliseconds per run (20 runs; raw samples
in `samples_ms` in the harness output):

| Delivery   | Mean  | Median | Min   | Max   | Std dev |
| ---------- | ----- | ------ | ----- | ----- | ------- |
| Cuprum     | 243.3 | 235.4  | 162.0 | 378.9 | 51.2    |
| subprocess | 236.8 | 215.1  | 190.6 | 386.9 | 53.9    |

Both are dominated by `ffprobe` process startup; the two distributions overlap
almost entirely, so the difference is not distinguishable from host noise.

`ffmpeg` audio extraction to normalized mono, milliseconds per run (20 runs):

| Delivery                | Mean   | Median | Min    | Max    | Std dev |
| ----------------------- | ------ | ------ | ------ | ------ | ------- |
| Cuprum, file-backed     | 1321.5 | 1284.4 | 1072.0 | 2105.8 | 235.4   |
| subprocess, file-backed | 1477.1 | 1412.4 | 927.4  | 2376.7 | 350.2   |
| Cuprum, piped           | 1374.0 | 1299.7 | 1074.7 | 2538.0 | 309.2   |

The distributions overlap heavily; extraction is CPU-bound in `ffmpeg`, and the
file-backed Cuprum route includes the atomic temp-file write described below.
Piped and file-backed delivery are within noise of each other.

Peak resident memory (MiB, whole harness):

| Scenario                                            | Peak RSS |
| --------------------------------------------------- | -------- |
| Probe and file-backed extraction only               | ~38      |
| After piped extraction of a 19,200,116-byte payload | 113.8    |

This is the one material finding. Piped delivery holds the whole payload in the
parent's heap; file-backed delivery keeps the parent flat. For a ten-minute
clip the payload is about 19 MB of PCM; for a longer clip it grows linearly,
which is why the adapter prefers file-backed delivery.

Slow-consumer backpressure, measured by `_cuprum_stream_backpressure`: a child
writes 500,000 numbered lines twice, once to a no-op observer and once to an
observer that sleeps 0.02 ms per line. Because callback time is not
backpressure, the child records its own finish time, and that number decides
the result:

| Observer | Total run | Child's own write time |
| -------- | --------- | ---------------------- |
| no-op    | 2.1 s     | 2.1 s                  |
| slow     | 62.5 s    | 60.4 s                 |

The child's own write time is 29× longer under the slow observer, so it was
blocked until the consumer caught up: Cuprum throttles the child through a
bounded queue rather than buffering its output. The line count matters. An
earlier attempt at 20,000 lines produced a 12.6 s total run while the child
finished in 0.2 s, which is the *buffered* case: that payload fits in the OS
pipe and Cuprum's queue, so it is not evidence of backpressure. The benchmark
therefore uses a payload large enough to exceed those buffers. This remains one
queue configuration, not a sweep of queue bounds.

Cancellation of a long extraction, seconds to return after a 1.0 s deadline:

| Implementation | Mean | Timeouts observed |
| -------------- | ---- | ----------------- |
| Cuprum         | 1.45 | 20 / 20           |
| subprocess     | 1.02 | 20 / 20           |

Cuprum returns about 0.4 s after the deadline in every run. Varying
`cancel_grace` from 0.5 s to 0.05 s moved the mean from 1.47 s to 1.38 s, so
the residue is not the grace period alone: it matches the guide's documented
post-exit cleanup allowances (terminal request, bounded end-of-file window, and
settlement). This is a real, stable cost of Cuprum's orderly teardown, and it
is the price of the cleanup guarantees BeatCue wants; it is recorded here so a
future latency budget can account for it rather than rediscovering it.

### Limitations

- One host, one clip length, one Python build. Concurrency, longer clips, and
  Windows are unmeasured.
- The reference is a single-process `subprocess.run`, not a tuned equivalent;
  it is meant as an order-of-magnitude baseline, not a rival implementation.
- Peak RSS is measured for the whole harness process, so it is an upper bound on
  Cuprum's own contribution, not an isolated measurement.

## API flexibility

Cuprum expressed every requirement in the technical design:

| Requirement                                     | Cuprum capability used                                           |
| ----------------------------------------------- | ---------------------------------------------------------------- |
| Argument lists, never shell strings             | `sh.make(...)(*argv)` with no shell                              |
| Approved program catalogue                      | `ProgramCatalogue.from_project`                                  |
| Explicit timeout on every run                   | `run_sync(timeout=...)`                                          |
| Termination before escalation                   | default teardown, `cancel_grace`                                 |
| Record executable identity                      | `CommandResult.resolved_path`                                    |
| Record environment keys, not values             | `ExecutionContext(env=...)` plus the adapter recording keys only |
| Capture streams when enabled                    | text capture and `run_bytes_sync`                                |
| Structured dependency error before side effects | `UnknownProgramError`, `FileNotFoundError`                       |

No execution site was blocked. Nothing required a private API, and no
downstream reimplementation was needed. The one place the adapter adds
behaviour is stdin: Cuprum inherits it, and BeatCue always supplies an explicit
source. That is a policy decision inside the adapter, not a workaround for a
missing capability.

The abstractions composed naturally with the hexagonal boundary: the domain
port returns domain outcome types, and Cuprum's types never leave the adapter.

## API ergonomics

Positive:

- `Program` as a distinct type prevents a program name being confused with an
  argument.
- Rejecting execution-option keywords at build time (`cwd=`, `timeout=`) with a
  message naming the right call is excellent and prevented a class of silent
  bugs.
- `CapturedResult.require_captured()` gives a checked narrowing from the
  permissive `CommandResult` without a cast.
- `run_bytes_sync()` is a clean, explicit mode rather than an encoding flag.

Friction:

- The default-inherited stdin (above) is the main one. It is surprising
  precisely because the guide's examples all pass an explicit input, so the
  default is never seen until a child blocks.
- `CommandResult` and `CapturedResult` are distinct dataclasses; code that
  funnels both into one outcome (as BeatCue's adapter does) must branch on the
  type or normalize first. The guide documents this but it is easy to miss.
- `result.duration` is a `float` of seconds on the result types BeatCue uses,
  while some Cuprum-adjacent code paths speak of durations as `timedelta`; the
  adapter converts explicitly.

### Before and after

Before (no production execution existed; the reference implementation the
benchmark uses):

```python
result = subprocess.run(
    ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(source)],
    capture_output=True,
    text=True,
    timeout=30,
    stdin=subprocess.DEVNULL,
    check=False,
)
if result.returncode != 0:
    ...
```

After:

```python
outcome = runner.run(
    CommandRequest(
        program="ffprobe",
        argv=("-v", "error", "-print_format", "json", "-show_format", str(source)),
        timeout_seconds=30.0,
    )
)
if not outcome.succeeded:
    ...
```

The adapter is longer than the one-liner, but it is where the catalogue, the
recording contract, the error taxonomy and the stdin policy live. Callers get a
domain outcome and never see a Cuprum type.

### Testability and CmdMox

CmdMox intercepts a Cuprum-built command cleanly, because Cuprum resolves the
program through `PATH` and CmdMox puts its shims first. The one interaction is
stdin: a CmdMox shim reads stdin to report its invocation, so an inherited
stdin makes the shim block until the deadline. Because the adapter always
supplies stdin, the mocks work without any test-specific arrangement. This is a
compatibility note worth recording: Cuprum and CmdMox are compatible provided
the caller supplies stdin.

## Engineering outcomes

Code added (excluding generated documentation and the lockfile):

| Area                                         | Lines added |
| -------------------------------------------- | ----------- |
| Domain ports, media values and errors        | 344         |
| Cuprum adapter, catalogue and media adapters | 885         |
| Composition root                             | 68          |
| Tests (CmdMox and real process)              | 1000        |
| Benchmark harness and clip generator         | 391         |

These are `git diff --numstat` totals between the baseline commit and the
adoption branch, excluding generated documentation and the lockfile.

Code removed: two lines. The production package launched no external commands
before this change, so there was no superseded process-management code to
delete. The one dependency change is the Cuprum pin itself; no new
process-management dependency was introduced.

`make .deps` now prepares the `core` extra as well as the `dev` group, because
the adapters import Cuprum and the gate must exercise the real dependency
rather than merely declare it. This is a change to the development environment,
not to the shipped package.

Migration effort: one working session. The dominant difficulty was the stdin
default and its interaction with CmdMox; the rest followed the guides closely.

Retained technical debt:

- The real-process tests are skipped when `ffprobe`/`ffmpeg` are absent, so a
  CI image without them would lose the operating-system coverage while the
  CmdMox tests still pass.
- The benchmark is a script, not a CI ratchet. It records numbers but does not
  fail a build on regression. Its backpressure case is a single configuration,
  not a sweep of queue bounds.
- The file-backed audio route writes atomically, which costs an extra
  `mkstemp` and rename per extraction. That is a deliberate safety trade (never
  a partial destination, never an overwritten file) and is not yet benchmarked
  against the direct-write form.
- FFmpeg audio delivery defaults to file-backed; the byte route is tested but
  not yet used by a caller.

## Upstream recommendations

### 1. Document the inherited-stdin default on the run reference

- **Observed problem:** `run_sync()` with no `stdin=` lets the child inherit the
  parent's standard input; a child that reads stdin blocks until its deadline.
  This cost the most debugging time in this adoption and interacted with
  command mocking.
- **Affected surface:** the users' guide's `run()`/`run_sync()` reference and
  the stdin section.
- **Minimal reproduction:** `/tmp` script that calls `run_sync()` on a program
  that reads stdin, with no `stdin=` argument, under a one-second timeout; it
  raises `TimeoutExpired` while the same call with `stdin=StdinInput(text="")`
  returns at once.
- **Impact:** moderate; it is a first-hour trap for any adapter that wraps
  Cuprum.
- **Suggested direction:** one sentence on the reference plus a "mocking" note.
  This overfits nothing; every adopter meets it.
- **Issue:** leynos/cuprum#819.

### 2. Note the `CapturedResult` / `CommandResult` split in the migration guide

- **Observed problem:** an adapter that returns one outcome type must branch on
  the result type, because a `CapturedResult` always carries strings while a
  `CommandResult` may carry `None`.
- **Affected surface:** the 0.2.0 migration guide's beta2 section and the
  results reference.
- **Impact:** low; the guide mentions it, but placement makes it easy to miss.
- **Suggested direction:** a "returning one outcome from both modes" recipe.
- **Issue:** leynos/cuprum#820.

### 3. Performance: confirm the teardown allowance

- **Observed problem:** cancellation returns about 0.4 s after a 1.0 s deadline,
  and lowering `cancel_grace` did not remove it.
- **Affected surface:** timeout and cancellation teardown.
- **Impact:** low for BeatCue; it matters for a tight latency budget.
- **Suggested direction:** an upstream note (or measurement) confirming that the
  residue is the documented cleanup allowance, so adopters can budget for it
  without re-measuring.
- **Issue:** leynos/cuprum#821.

No defect was found in Cuprum. Every recommendation above is documentation or
measurement; none proposes a feature that would overfit BeatCue.
