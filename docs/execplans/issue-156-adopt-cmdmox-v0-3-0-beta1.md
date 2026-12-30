# Adopt CmdMox v0.3.0-beta1

This ExecPlan is a living document. The sections `Progress`,
`Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must
be kept up to date as work proceeds.

This document must be maintained in accordance with `.rules/`. There is no
`PLANS.md` at the repository root; this plan follows the repository
documentation style guide.

## Purpose / big picture

BeatCue's command and media adapters are covered by CmdMox contract tests that
replace `ffprobe` and `ffmpeg` with PATH shims. The repository previously pinned
`cmd-mox>=0.2` and locked 0.2.0. This change adopts the published CmdMox
**0.3.0b1** prerelease, vendors the matching upstream guides from the release
tag, migrates the tests to the 0.3 public API, verifies behavioural equivalence
and performance, and records actionable findings for upstream.

Observable outcome: the development environment installs `cmd-mox==0.3.0b1`,
the CmdMox-backed contract tests and the architecture boundary test run on the
0.3 public API only, the vendored guides carry provenance for tag
`v0.3.0-beta1`, every applicable migration-guide section is addressed, and the
performance measurements, mutation checks, and postmortem are recorded in the
repository.

## Constraints

- Published dependency only: `cmd-mox==0.3.0b1` from PyPI. No unreleased
  checkout or Git-pinned substitute.
- Both guides are vendored from the exact tag commit
  `8eca9687054742ea6f33c22a45b05e8d8ad578cd` with the documented vendoring tool
  and must not be edited by hand.
- Tests use only documented public CmdMox APIs (`cmd_mox.__all__`, the
  `cmd_mox.pytest_plugin` entry point, and documented public modules). No
  imports from `cmd_mox.controller`, `cmd_mox.command_runner`,
  `cmd_mox.expectations`, or `cmd_mox.ipc.server`.
- Real-process tests for operating-system behaviour stay independent of
  CmdMox; every deliberately unmocked execution site is recorded.
- `scripts/uv_gate.py` is vendored byte for byte and out of scope.
- Domain code must not import `cmd_mox`; Hecate keeps the boundary check.
- No workaround for a CmdMox defect or missing capability; record the gap and
  its consequences and link an upstream issue instead.

## Progress

- [x] Verified `cmd-mox==0.3.0b1` on PyPI (uploaded 2026-12-11) and confirmed
  the sdist and wheel digests and GitHub release attestations.
- [x] Resolved `v0.3.0-beta1` to commit
  `8eca9687054742ea6f33c22a45b05e8d8ad578cd` via `git ls-remote`, independently
  of the vendoring tool, and confirmed the distribution matches the tag.
- [x] Recorded the baseline revision
      (`794194ecbf267de828a202a772baaa1467f22ebc`)
  and dependency versions, and corrected the survey: CmdMox is used by 27
  contract tests, not only the architecture checker.
- [x] Vendored `cmd-mox-users-guide.md` and
  `cmd-mox-v0-3-0-migration-guide.md` at the verified tag and recorded
  provenance, invocation, digests, and reproducibility.
- [x] Pinned `cmd-mox==0.3.0b1`, regenerated `uv.lock`, and updated the
  dependency-wiring contract test.
- [x] Registered the pytest plugin once in `tests/conftest.py` and migrated
  tests to public imports and 0.3 matchers.
- [x] Strengthened the environment-overlay test to observe the shim-captured
  environment, after mutation testing exposed that `with_env()` injects rather
  than checks caller-supplied values.
- [x] Collected interleaved microbenchmarks and suite timings for 0.2.0 and
  0.3.0b1, including the teardown improvement.
- [x] Ran mutation checks against both versions and confirmed every previously
  detected failure is still detected, plus the environment mutation now fails.
- [x] Updated documentation indexes, contributor guidance, scripting
  standards, and the technical design.
- [x] Wrote the adoption record, validation evidence README, and adoption
  postmortem; raised upstream issue `leynos/cmd-mox#596`.
- [x] Completed iterative CodeRabbit review; the final pass reported zero
  findings.
- [x] Ran the full local deterministic gates and pushed; opened draft pull
  request #166 with green CI (`lint-test`), and resolved the CodeScene delta
  finding.
- [ ] Complete the hosted completeness assessments and merge the pull request
  (in progress).

## Surprises & Discoveries

- The original issue survey examined revision `c59bd5e`, before commit
  `06ceb6c` added the CmdMox contract tests. At the implementation baseline,
  CmdMox is genuinely required by 27 tests in three modules, so the dependency
  is kept and pinned rather than removed.
- The CmdMox 0.3 shim's shebang is `#!/usr/bin/env python3`. Invoking
  `.venv/bin/python -m pytest` directly, with `/usr/bin/python3` (3.12) first on
  `PATH`, makes the shim fail with
  `AttributeError: module 'platform' has no attribute 'system'` (upstream #425).
  `make test` goes through `scripts/uv_gate.py`, which puts `.venv/bin` first
  on `PATH`, so the suite passes; direct invocations need the same prefix.
- The 0.3 shim is about 50 ms slower per invocation than 0.2 on this host
  (median success path 146.3 ms versus 95.9 ms), matching upstream #538. The
  serial suite still moved faster because 0.2.0 paid roughly 0.49 s of teardown
  per CmdMox test, while 0.3.0b1 tears down in about 0.08 s.
- 0.2.0 logs an `IPC received malformed JSON` traceback to stderr when a
  CmdMox test is torn down after an invocation; 0.3.0b1 no longer does.
- `with_env()` injects the expectation's variables into the invocation and only
  raises when the caller supplies a conflicting value. It does not verify that
  the caller supplied them, so the original environment-overlay test passed
  even with the adapter's overlay removed. Upstream issue #596 records this
  documentation/API ambiguity.
- CmdMox 0.3 `Invocation` has no working-directory field (upstream #544), so
  the CmdMox test can assert only that the adapter records the request's `cwd`;
  the independent real-process test verifies the child actually runs there.

## Decision Log

- **Pin exact beta.** The repository already pins prereleases explicitly; the
  0.3 public API is what the migration implements, so `cmd-mox==0.3.0b1` is
  pinned and locked.
- **Keep the dependency.** Real CmdMox contract tests and the architecture
  boundary test exercise it; it is not unused.
- **Vendored guides excluded from Ruff formatting.** Ruff formats Python code
  fences inside Markdown. Excluding the generated guides preserves the
  vendoring tool's byte-for-byte reproducibility; mdtablefix and markdownlint
  still check them.
- **Plugin registration in `tests/conftest.py`.** The users' guide documents
  one root-conftest registration; the three per-module declarations are removed.
- **Public imports only.** `CmdMox`, `Invocation`, and `Regex` are imported
  from `cmd_mox`; `Invocation` no longer comes from `cmd_mox.ipc`.
- **Literal matchers and `Regex`.** The verbose lambda vector in the ffmpeg
  atomic-write test becomes literal strings plus `Regex(r"\.wav$")`, the
  documented 0.3 comparator form, with clearer mismatch diagnostics.
- **Observe environment forwarding through the journal.** `with_env()` cannot
  prove the caller passed a variable; the test asserts on
  `cmd_mox.journal[0].env` instead, which fails when the overlay is dropped.
- **Raise #596 for the `with_env()` wording.** It is a documentation/API
  ambiguity that caused a masked test, with a minimal reproduction.

## Measurements

Raw data lives in `docs/validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/`;
analysis is in
[the postmortem](../postmortems/cmd-mox-v0-3-0-beta1-adoption.md).

- Shim latency (median, 50 samples, final Cuprum-launched run): success 109.5
  ms (0.2.0) to 140.8 ms (0.3.0b1), +31.3 ms (+28.6%); error 93.4 ms to 139.2
  ms, +45.8 ms (+49.1%). The shared host is noisy: earlier 50-sample direct
  runs measured 107.7 ms to 164.1 ms, 95.9 ms to 146.3 ms, 96.3 ms to 153.1 ms,
  and 111.2 ms to 145.3 ms, and 92.3 ms to 144.2 ms on the error path; the
  direction and size of the success-path regression agree with upstream #538.
- Controller lifecycle (median, 100 samples): 3.22 ms (0.2.0) to 1.71 ms
  (0.3.0b1).
- Lifecycle including one invocation (median, 50 samples): 597.0 ms (0.2.0)
  to 214.8 ms (0.3.0b1), with 0.2.0's teardown wait of about 0.5 s after an
  invocation as the likely main contributor; the trigger was not isolated.
- Target-module serial wall clock (median of 3 rounds): 20.44 s to 10.80 s;
  xdist: 6.80 s to 6.83 s (noise). Full suite serial: 26.76 s to 17.46 s;
  xdist: 8.53 s to 8.55 s (noise).
- Mutation checks: nine mutants across argv, environment, stdin, exit code,
  ffprobe arguments, ffprobe parse, ffmpeg arguments, expectation mismatch, and
  double name, with unmodified controls for each focused test. Eight fail on
  both versions; the environment-overlay mutant is detected only on the
  upgraded suite because the test now observes the shim-captured environment.

## Outcomes & Retrospective

Adoption is implemented and documented; all deterministic gates and review
remaining are tracked in the delivery status below. The main lessons are that
the dependency survey had to be re-baselined after post-survey test additions,
that the shim-startup regression is real but smaller in suite-level effect than
the teardown improvement it accompanies, and that `with_env()`/cwd limitations
need explicit documentation or journal-based assertions.

## Delivery status

Branch: `issue-156-adopt-cmdmox-v0-3-0-beta1` (issue
[#156](https://github.com/leynos/beatcue/issues/156)).

Progress: dependency pinned, guides vendored, tests migrated and strengthened,
performance and mutation evidence collected, documentation written, CodeRabbit
review clean, local gates green, pull request #166 open with green CI and a
clean CodeScene delta. Remaining: hosted completeness assessments and merge.
