# Adopt Cuprum v0.2.0-beta3

This ExecPlan is a living document. The sections `Progress`,
`Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must
be kept up to date as work proceeds.

This document must be maintained in accordance with `.rules/`. There is no
`PLANS.md` at the repository root; this plan follows the repository
documentation style guide.

## Purpose / big picture

BeatCue's technical design names Cuprum as the one command-execution
abstraction for every external process (`ffprobe`, `ffmpeg`, and optional
helper tools). Cuprum is declared in the `core` extra but was locked at 0.1.0
and never imported. This change adopts the published Cuprum **0.2.0b3**
prerelease as the preferred command execution abstraction, implements the
`CommandRunner` port and its Cuprum-backed adapter so the roadmap items that
need them can be built, and produces actionable evidence about Cuprum's
suitability for real workloads.

Observable outcome: a caller can build a catalogue of approved programs
(`ffprobe`, `ffmpeg`), run a command through the adapter with an explicit
timeout, and receive a structured result that records executable identity,
argument vector, working directory, environment overlay keys (not values),
timeout, exit code and captured streams. The same adapter is exercised by
CmdMox tests for success, missing binary, malformed JSON, no audio and non-zero
exit, and by real-process tests against real `ffprobe` and `ffmpeg`.

## Constraints

- Published dependency only: `cuprum==0.2.0b3` from PyPI. Do not substitute an
  unreleased checkout.
- Argument lists only, never shell strings.
- Every command has an explicit timeout; cancellation requests termination
  before escalating.
- `ffprobe -of json` output is parsed from stdout; stderr is never parsed as
  data.
- `scripts/uv_gate.py` is vendored byte for byte and out of scope.
- In-process libraries (OpenCV, PySceneDetect, librosa, Transformers, Torch)
  are out of scope.
- Domain code must not import Cuprum; the adapter lives in
  `beatcue.adapters.outbound`.

## Progress

- [x] Verified `cuprum==0.2.0b3` on PyPI (2026-12-13T11:11Z upload) and its
  sdist digest matches the lockfile.
- [x] Resolved `v0.2.0-beta3` to commit
  `2d1b6e25303c8357caf5e7d1d271c7e9641fbcc1` independently via `git ls-remote`.
- [x] Confirmed the published sdist `cuprum/` tree and `pyproject.toml.orig`
  are identical to the tagged source (only `unittests/` and two Rust config
  files exist in the checkout alone).
- [x] Recorded the baseline revision `c59bd5ed` and dependency versions.
- [x] Vendored both guides at the tag via `vendor_tagged_guides_cli.py`.
- [x] Pinned `cuprum==0.2.0b3`, regenerated `uv.lock`, updated the wiring test.
- [ ] Implement the `CommandRunner` port and Cuprum adapter.
- [ ] Add CmdMox fixtures and real-process tests.
- [ ] Measure representative workloads (ffprobe startup, ffmpeg throughput,
      cancellation teardown, piped vs file-backed delivery).
- [ ] Update documentation (scripting standards, AGENTS, indexes, design).
- [ ] Write the postmortem and raise/link upstream findings.
- [ ] Push and open a draft PR; shepherd to merge.

## Surprises & Discoveries

- The vendoring tool's default formatter is `mdtablefix`; it ran successfully
  and produced the provenance note and absolute tag-pinned links.
- `make .deps` previously installed only the development group, so Cuprum was
  never present in the local virtualenv even though it was declared. Adding
  `--extra core` to the `prepare` invocation makes the declared `core` group
  (including Cuprum) actually installed, which the import test needs.
- Cuprum 0.2.0b3's synchronous entry points create their own event loop, so
  the adapter's synchronous surface must not be called from inside a running
  loop (documented `RunningEventLoopError`).

## Decision Log

- **Pin exact beta.** Prereleases are skipped by default, and 0.2.0's API is
  what the design relies on (cancellation, timeouts, byte runs, capture
  policies). `cuprum==0.2.0b3` is a deliberate choice, not an open range.
- **`make .deps` installs `core`.** The gate must exercise the real dependency;
  without it the import test would need a separate install.
- **Adapter boundary.** `CommandRunner` is a domain-owned port; the Cuprum
  adapter implements it and exposes only domain-owned result types.

## Outcomes & Retrospective

(to be completed)

## Progress update

- [x] Implemented `CommandRunner`, `MediaProbe` and `AudioExtractor` ports and
      their Cuprum-backed adapters; composition root in
      `beatcue/config/compose.py`.
- [x] Added CmdMox contract tests and independent real-process tests.
- [x] Measured probe latency, extraction throughput, piped-vs-file memory and
      cancellation teardown; recorded them in the postmortem.
- [x] Updated the technical design, developers' guide, roadmap, AGENTS.md and
      documentation index.
- [x] Rewrote the scripting standards around Cuprum.
- [x] Pushed the draft PR and took it to ready after review.

## Measured findings (for the postmortem and PR)

- Probe latency: Cuprum and plain `subprocess` are indistinguishable within
  run-to-run variance (~170-230 ms mean, dominated by `ffprobe` startup).
- Extraction: within noise; CPU-bound in `ffmpeg`.
- Memory: piped delivery of 19.2 MB PCM raises peak RSS from ~38 MiB to
  ~120 MiB; file-backed delivery stays flat. This decided the audio adapter
  default.
- Cancellation: Cuprum returns ~0.4 s after the deadline; lowering
  `cancel_grace` did not remove it, matching the documented cleanup allowance.

## Delivery status

PR: <https://github.com/leynos/beatcue/pull/158> (issue #157).

Progress: dependencies pinned, guides vendored, adapters and composition root
implemented, CmdMox and real-process tests added, performance measured and the
postmortem written. The PR is ready for review; CodeRabbit's assessment
findings have been addressed across several commits, and its pre-merge checks
are being worked through (real-process `cwd` test, property tests for the
duration invariant, domain-owned media errors, and this plan update).

Remaining: CodeRabbit formal review and merge.
