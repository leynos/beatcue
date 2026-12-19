# Architectural decision record (ADR) 011: walking-skeleton subprocess boundary and media-tools test tier

## Status

Accepted (2026-12-18). The real-I/O walking skeleton puts every external
process behind the domain `CommandRunner` port and the Cuprum adapter, proves
the probe-sample-cue-write path with both CmdMox shims and real `ffprobe` and
`ffmpeg` binaries, and keeps the real binaries in a separate strict test tier.

## Date

2026-12-18.

## Context and problem statement

Roadmap item 1.3.1 needs one observable path from a real video file through the
hexagonal boundaries to a WebVTT output. That path must prove that BeatCue can
probe media, sample a frame, build a cue, and publish a file without leaking
Cuprum or media-tool types into the domain. It must also stay cheap to test on
developer machines that do not have the media tools installed, while ensuring
Continuous Integration (CI) cannot silently skip the real-binary proof.

The walking skeleton is proof-only. It must not pre-empt the production
analysis pipeline owned by later roadmap items, and its synthetic cue kind must
not quietly freeze the BeatCue JSON schema.

## Decision drivers

- Keep one process boundary backed by Cuprum and an explicit program allowlist.
- Prove the path with real binaries without making ordinary `make test` depend
  on host-installed media tools.
- Keep domain values immutable, validated, and free of infrastructure types.
- Make the proof's failure modes structured and diagnosable.
- Keep output publication atomic and WebVTT syntax valid.

## Options considered

| Option                                                 | Trade-offs                                                                                                               | Outcome           |
| ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------ | ----------------- |
| Direct `subprocess` calls in each media adapter        | Smallest adapter code; duplicates timeout, allowlist, and error translation and bypasses the design's Cuprum boundary.   | Rejected          |
| One declared media-tools test tier, skipped by default | Keeps `make test` usable without FFmpeg; strict switch and CI job prevent a silent skip.                                 | Accepted          |
| Run FFmpeg once and collect numbered PPM frames        | Fewer processes; eager decoding, disk proportional to duration × rate, and timestamps that need not match `i / f`.       | Rejected          |
| OpenCV `VideoCapture` frame sampling                   | Fast and spatial; bypasses the subprocess proof and pulls the optional media stack into the skeleton.                    | Deferred to 3.1.2 |
| Keep all media-tools tests in the coverage lane        | One job; a missed CmdMox expectation could silently call a real binary, and coverage obligations would depend on FFmpeg. | Rejected          |

_Table 1: Walking-skeleton boundary and test-tier options._

## Decision outcome

- **Process boundary (D1).** The domain owns `CommandRunner`,
  `CommandRequest`, `CommandOutcome`, and `BytesCommandOutcome`.
  `CuprumCommandRunner` is the only adapter that starts a process. It takes an
  explicit `ProgramCatalogue`, resolves every program through it, always
  supplies stdin, and records executable identity, argument vector, working
  directory, environment keys (not values), timeout, exit status, and captured
  streams. `build_walking_skeleton` assembles one shared runner whose allowlist
  is exactly `{"ffprobe", "ffmpeg"}`.
- **Frame sampling (D2).** `FfmpegFrameSampler` runs one `ffmpeg` invocation per
  sample time, requests one binary PPM (`P6`) file in a private temporary
  directory, parses the pixels, removes the directory before yielding, and
  stops when FFmpeg exits 0 without creating a file. It maps `0:V:0`, the first
  non-attached video stream, so it samples the same stream
  `ProbedMedia.video_stream` describes rather than FFmpeg's default
  highest-resolution choice, and passes `-noautorotate` before `-i` so a
  display matrix cannot swap the decoded PPM dimensions away from the probe's
  coded stream dimensions. Its PPM parser consumes the single whitespace byte
  the specification requires after `maxval`, so an LF immediately following a
  CR separator remains the first pixel byte; a two-byte CRLF header is accepted
  only when treating it as one separator yields the expected payload length. It
  probes one frame past `max_samples` (default 2,400, the design's 10.1 frame
  budget): an exact-cap stream ends cleanly, while a further frame raises
  `FrameSamplingError`. This is a skeleton-only sampler: at the design bounds
  it can spawn about 2,400 processes and move roughly 15 GB of temporary files
  for 1080p input. Roadmap 3.1.2 chooses the production sampler; OpenCV
  `VideoCapture` is its main candidate.
- **Probe contract and WebVTT syntax.** `FfprobeMediaProbe` requests
  `format_name`, `codec_name`, and audio `sample_rate` in addition to timing
  and dimensions, preserving the existing `ProbedMedia` contract, and rejects a
  selected video stream without usable frame rate or dimensions at the probe
  boundary with source, reason, and command outcome attached. A non-zero exit
  message includes at most the last 2,000 characters of standard error, and
  translated command failures preserve the source path and reason. The WebVTT
  header emits the required blank line after `WEBVTT` (`WEBVTT\n\nNOTE ...`)
  and the tests validate the file-body grammar independently of snapshots.
- **Proof through a test tier (D4).** The `media_tools` pytest marker identifies
  tests that need the real binaries. `BEATCUE_REQUIRE_MEDIA_TOOLS` accepts
  unset, empty, or `0` (skip when a tool is absent), `1` (fail when a tool is
  absent and turn any skipped `media_tools` report into a failure), and fails
  on any other value. The decision is enforced through the session fixture
  before any tool-presence skip, so an invalid value is reported even when a
  tool is missing. `make test-media` runs the tier with strict mode. A separate
  `walking-skeleton` CI job runs on `ubuntu-24.04`, installs FFmpeg from the
  Ubuntu archive with retries, reports both versions, and runs
  `make test-media`. Real-process tests and fixture generation use 10-second
  command deadlines, below pytest's 30-second timeout, so a stalled child is
  cleaned up before pytest stops the test. The coverage lane is unchanged.
- **Capability and error mapping (D5, D6, D16).** Cuprum is pinned as
  `cuprum==0.2.0b3`; the composition root imports its adapter lazily and turns
  a missing `core` extra into `DependencyUnavailableError`. Every request
  carries an explicit finite positive deadline; Cuprum enforces it natively and
  sends a termination request with a configured grace period before escalation.
  The adapter translates a running-event-loop refusal to
  `CommandRunnerContextError`, a missing, non-executable, or malformed
  executable to `CommandUnavailableError`, a missing or inaccessible working
  directory to `CommandSpawnError`, and a timeout to `CommandTimeoutError`.
  Every command error retains its originating `CommandRequest`, while
  diagnostics render only safe fields such as the program and reason and never
  environment values. On `main`, the development environment already installs
  the `core` extra and pins Cuprum, so the earlier plan's `beatcue[core]`
  self-reference was not needed.
- **Cue proof and provisional kind (D8, D12).** The skeleton creates one
  `CueKind.KEYFRAME` cue marked synthetic in provenance. A frame period that
  floating-point rounding collapses is widened to the next representable time,
  preserving `start < end <= duration` for a frame inside the media. `KEYFRAME`
  is provisional: roadmap 2.2.1 must adopt it (amending design §12) or remove
  it before the BeatCue JSON schema freezes. `channel_means` exists only in the
  skeleton application module to produce reproducible proof features; design §8
  and [ADR 0001](adr-0001-colourgram-domain-boundary.md) leave the eventual
  owner of colourgram-style feature extraction open for the design owner.
- **Lifecycle.** Roadmap 3.3.2's `AnalyseVideo` supersedes
  `RunWalkingSkeleton`. At that point the skeleton use case is deleted and the
  real-tools media-tools scenario retargets `AnalyseVideo`.

## Consequences

- Every external command in production code has one implementation and one
  allowlist. Adding a program is a reviewed catalogue change.
- `make test` remains runnable on hosts without FFmpeg; CI proves the real
  binary path in a dedicated job.
- A missing optional Cuprum capability fails with a clear dependency error
  instead of an import-time crash.
- The skeleton adds a deliberately temporary use case, cue kind, and
  proof-only helper that later roadmap items must replace or absorb.
- The event-loop guard is explicit: synchronous runs are refused inside a
  running event loop and must be called from synchronous code or a worker
  thread.

## Known risks

- FFmpeg's YUV-to-RGB conversion differs slightly between versions; real-tool
  assertions compare mean colour within a tolerance, and exact values are
  snapshotted only for CmdMox and in-memory paths.
- `FFmpeg` may change its end-of-stream behaviour (exit 0 and no output file);
  the media-tools tier would fail if that changed.
- The skeleton's per-frame process model does not scale to long videos and is
  bounded by `max_samples`; it is not a production sampling strategy.
- The provisional `KEYFRAME` kind becomes public when BeatCue JSON is
  implemented, so roadmap 2.2.1 must revisit it before schema freeze.
