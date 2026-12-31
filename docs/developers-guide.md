# BeatCue developers' guide

This guide is for contributors implementing BeatCue. It summarizes the
architecture, package boundaries, tooling, and verification expectations that
turn the [technical design](beatcue-technical-design.md) and
[roadmap](roadmap.md) into code.

Read `AGENTS.md` before changing the repository. It defines the required local
workflow, quality gates, and documentation standards.

## Current repository state

The repository currently contains:

- the Python package skeleton in `beatcue/`;
- a smoke-check package API, `beatcue.hello()`;
- an internal real-I/O walking skeleton that probes, samples, and writes one
  WebVTT cue through the domain, application, and adapter boundaries;
- the technical design in `docs/beatcue-technical-design.md`;
- the development roadmap in `docs/roadmap.md`;
- this guide and the users' guide.

The walking skeleton is proof-only: no user command or public CLI is available
yet. The planned video-analysis API and CLI are not implemented, so do not
document planned commands as available until the implementation lands.

The v1 implementation boundary is deterministic cue extraction for single-scene
or single-shot videos. Semantic annotation, object tracking, OTIO enrichment,
remote model execution, graphics processing unit (GPU) scheduling, and advanced
segmentation are post-v1 unless a later design update changes the boundary.
[ADR 0008](adrs/adr-0008-v1-object-tracking-boundary.md) records the selected
object-tracking boundary for that later work.
[ADR 0006](adrs/adr-0006-v1-local-only-model-and-privacy-policy.md) records the
v1 local-only model and privacy policy: remote model execution is out of scope
until a separate privacy and credentials design is accepted.

## Architectural rules

BeatCue uses hexagonal architecture. Dependencies point inward:

```plaintext
CLI and library adapters -> application services -> domain model and ports
outbound adapters        -> domain-owned ports
```

The main rule is simple: domain code must not import infrastructure. Domain
modules should not import `cyclopts`, `rich`, `cv2`, `librosa`, `transformers`,
`cuprum`, `cmd_mox`, `msgspec`, `opentimelineio`, `torch`, filesystem adapters,
or CLI modules.

Production package boundaries:

- `beatcue.domain`: Pure domain values, cue types, feature summaries,
  invariants, and port protocols.
- `beatcue.application`: Use cases that orchestrate domain services through
  injected ports.
- `beatcue.adapters.inbound`: Driving adapters such as the Cyclopts CLI and
  library facade.
- `beatcue.adapters.outbound`: Driven adapters for media probing, frame
  sampling, audio, vision, model inference, writers, jobs, profiles, and
  command execution.
- `beatcue.config`: Composition root that binds configuration to concrete
  adapters.

Every external dependency enters through an adapter. Application services
receive adapters through constructor injection or explicit composition
functions. Avoid module-level singletons for services, command runners, model
instances, or stores.

BeatCue enforces these import-direction rules with
[Hecate](https://github.com/leynos/hecate), pinned in the development
dependencies and configured by `[tool.hecate]` in `pyproject.toml`. Run the
gate directly with:

```bash
make check-architecture
```

The ordinary lint target also runs Hecate after Ruff and Pylint:

```bash
make lint
```

Hecate scans the current `beatcue/` package and reports `ARCH001` when a module
imports a forbidden architecture group. The policy groups are ordered: specific
prefixes such as `beatcue.adapters.outbound` must appear before broader
prefixes such as `beatcue.adapters`. Keep documented exceptions as
`[[tool.hecate.ignore_imports]]` entries with a non-empty reason; do not use
ignores to mask real boundary violations.

The production boundary packages exist only where they express the
architecture. Keep their `__init__.py` files free of cross-layer imports. Add
behaviour modules only when the corresponding roadmap work lands. BeatCue tests
should cover BeatCue-specific policy examples and leave parser, configuration,
and re-export internals to Hecate's own test suite.

## Domain and application APIs

The domain owns the canonical value objects:

- media metadata;
- time ranges;
- feature summaries;
- cue kinds;
- cues;
- object observations;
- diagnostics;
- provenance.

Domain values should be immutable where practical. Validate invariants at the
boundary:

- `0 <= start_seconds <= end_seconds`;
- confidence values are finite and within `[0.0, 1.0]`;
- cue IDs are stable for the same input, configuration, and cue order;
- semantic annotations cannot create timing cues without deterministic timing
  evidence.

The walking-skeleton implementation in
[ADR 0011](adrs/adr-0011-walking-skeleton-subprocess-boundary-and-media-tools-tier.md)
introduces frozen, keyword-only domain records:

- `TimeRange`, `Cue`, `AnalysisResult`, `MediaMetadata`, `PixelBuffer`, and
  `FrameSample` are immutable and constructed with keywords. `PixelBuffer.data`
  is packed row-major 8-bit RGB, and `FrameSample.timestamp_seconds` is the
  presentation timestamp of the sampled frame.
- `Cue.features` and `Cue.provenance` are key-sorted, unique tuples of
  `(name, value)` pairs rather than mappings, so a cue remains hashable and
  pickleable. `CueKind.KEYFRAME` is provisional; roadmap 2.2.1 must adopt or
  remove it before the BeatCue JSON schema freezes.
- `RunWalkingSkeleton` and `channel_means` in
  `beatcue/application/walking_skeleton.py` are proof-only walking-skeleton
  helpers. Roadmap 3.3.2 replaces them with `AnalyseVideo`; see ADR 0011 for
  the lifecycle.

Application services own workflows such as `AnalyseVideo`, profile management,
job recovery, and `agent-context` generation. They coordinate ports but should
not know whether a frame came from OpenCV, a caption came from Transformers, or
an external command ran through a particular binary path.

## Ports and adapters

Define port protocols in the domain using domain language. Keep each port
minimal and cohesive.

Required driven ports from the design include:

- `MediaProbe`;
- `FrameSampler`;
- `AudioExtractor`;
- `AudioFeatureExtractor`;
- `SceneDetector`;
- `MotionExtractor`;
- `ObjectTracker`;
- `SemanticAnnotator`;
- `CueWriter`;
- `JobLedger`;
- `ProfileStore`;
- `CommandRunner`.

The implemented walking-skeleton ports in `beatcue/domain/ports.py` are
structural `typing.Protocol` types. Their value contracts are:

- `CommandRunner.run` and `run_bytes` take a
  `CommandRequest(program, argv, timeout_seconds, cwd=None, environment=None, stdin_text=None)`
  and return a `CommandOutcome` (decoded text) or a `BytesCommandOutcome`
  (child bytes). Both outcomes record the program, argv, cwd, sorted
  environment overlay keys (never values), timeout, exit status, captured
  streams, duration, and resolved executable path. Every request must carry a
  finite positive timeout, and a program outside the approved catalogue is
  refused before a process starts.
- `MediaProbe.probe` returns `ProbedMedia` (or `MediaMetadata` when an adapter
  already supplies normalized metadata).
- `FrameSampler.sample` returns lazily produced `FrameSample` values carrying
  the requested presentation timestamp and `PixelBuffer`.
- `CueWriter.write` consumes `AnalysisResult` and returns
  `WriteResult(path, cue_count)`.
  [ADR 0011](adrs/adr-0011-walking-skeleton-subprocess-boundary-and-media-tools-tier.md)
  records these walking-skeleton boundaries.

Adapters implement these protocols and convert infrastructure types into domain
types before returning. Do not leak NumPy arrays, OpenCV frames, Pydantic
models, Cuprum result types, or Transformers objects into domain APIs unless a
design update explicitly changes that contract.

`ObjectTracker` is a domain-owned post-v1 port. Keep tracker protocols and
track lifecycle values in the domain. Keep detector adapters, tracker adapters,
model clients, OpenCV objects, Transformers objects, Torch tensors, Pillow
images, and remote service clients outside the domain. The first tracker should
use deterministic centroid association over plain detector observations, so
fixtures can prove stable track IDs, entry and exit edges, missing detections,
and confidence handling without model inference.

Future model adapters must follow
[ADR 0006](adrs/adr-0006-v1-local-only-model-and-privacy-policy.md). Backends
advertise locality and capabilities explicitly through the configured
capability set; do not infer remote support from an installed package, model
name, or adapter brand. A requested remote backend that is not configured must
fail before inference with a capability error that names the backend and points
to the local-only v1 policy. Adapters must not silently fall back from local
execution to remote execution, and local adapters should use explicit offline
or local-file controls where their underlying libraries provide them.

## Subprocess tooling

All external commands must run through the Cuprum-backed command adapter. Do
not call `subprocess.run`, `os.system`, or shell strings directly from BeatCue
code.

BeatCue pins `cuprum==0.2.0b3` and reads its behaviour from the vendored
[docs/cuprum-users-guide.md](cuprum-users-guide.md) and
[docs/cuprum-v0-2-0-migration-guide.md](cuprum-v0-2-0-migration-guide.md).
Those two files are generated imports from the release tag; do not edit them by
hand. Repository-owned provenance lives in
[Cuprum command runner adoption](cuprum-adoption.md).

The command catalogue should start with:

- `ffprobe`;
- `ffmpeg`;
- optional helper commands required by documented adapters.

The command adapter records argument vectors, working directory, timeout, exit
code, and captured output when enabled. It must record environment overlay keys
without recording secret values.

Adapter layout:

- `beatcue/domain/ports.py` owns the `CommandRunner`, `MediaProbe`,
  `FrameSampler`, `CueWriter` and `AudioExtractor` protocols and the domain
  outcome types. Domain code must not import `cuprum`.
- `beatcue/adapters/outbound/commands_catalogue.py` declares the approved
  programs. Adding a program is a policy change and should be reviewed as one.
- `beatcue/adapters/outbound/commands_cuprum.py` is the one place that starts a
  process. It supplies stdin explicitly, maps Cuprum exceptions onto
  `beatcue.domain.command_errors`, enforces the catalogue, and never records
  environment values. Missing, non-executable, or malformed programs map to
  `CommandUnavailableError`, while missing or inaccessible working directories
  remain `CommandSpawnError`. Every command error carries its originating
  `CommandRequest`; messages expose only safe fields such as the program and
  reason, never environment values. `commands_catalogue.py` centrally declares
  the approved programs (`ffprobe` and `ffmpeg`), and the composition root
  builds the one shared runner's catalogue from it; the frame sampler also
  exports its `REQUIRED_PROGRAMS` declaration.
  [ADR 0011](adrs/adr-0011-walking-skeleton-subprocess-boundary-and-media-tools-tier.md)
  records the boundary and allowlist decision.
- `beatcue/adapters/outbound/media_ffprobe.py` builds the `ffprobe -of json`
  request and runs it through the injected runner; `media_ffprobe_parse.py`
  contains the pure document mapping. The request preserves `format_name`,
  `codec_name`, and audio `sample_rate` for callers of `ProbedMedia`, and the
  parser rejects a selected video stream without usable frame rate or
  dimensions at the probe boundary with source, reason, and command outcome
  attached. Standard error is diagnostic text and is never parsed as data; a
  non-zero exit message includes at most its last 2,000 characters, and
  translated command failures preserve the source path and reason.
- `beatcue/adapters/outbound/frames_ffmpeg.py` samples one PPM frame per
  invocation through the runner, validates the PPM header and payload, and
  exposes the pure `parse_ppm` helper. The parser consumes exactly one
  whitespace separator after `maxval`, so a CR separator followed by LF keeps
  the LF as pixel data while a legacy CRLF header is still accepted when it
  yields the expected raster length. It maps `0:V:0` so it samples the same
  first non-attached video stream that `ProbedMedia.video_stream` selects, and
  passes `-noautorotate` before `-i` so display-matrix rotation cannot swap the
  decoded PPM dimensions away from the probe's coded stream dimensions. It
  probes one frame past `max_samples` so an exact-cap stream ends cleanly while
  a further frame raises `FrameSamplingError`.
- `beatcue/adapters/outbound/media_ffmpeg_audio.py` prefers file-backed audio
  delivery and offers byte delivery for callers that cannot touch disk.
- `beatcue/adapters/outbound/writers_webvtt.py` renders one WebVTT document in
  memory, including the blank line after the `WEBVTT` signature required by the
  WebVTT file-body grammar, and publishes it atomically through a temporary
  file. Publication is the commit point; temporary-file cleanup is best-effort,
  so a post-publication cleanup failure emits a `RuntimeWarning` and leaves the
  published target in place even when warning filters turn that warning into an
  error, while a pre-publication cleanup failure adds a note to the original
  publication error without masking it.
- `beatcue/config/compose.py` is the composition root that wires them,
  including `build_walking_skeleton`, which builds one shared runner allowed
  exactly `{"ffprobe", "ffmpeg"}` and raises `DependencyUnavailableError` when
  the optional Cuprum capability cannot be imported.

`tests/test_no_subprocess_imports.py` scans `beatcue/**/*.py` to keep direct
`subprocess`, `pty`, `os.system`, `os.popen`, `os.spawn*`, `os.exec*`, and
`asyncio.create_subprocess_*` usage out of production code.
`tests/test_command_ports.py` and the adapter test modules cover the port and
catalogue contracts.

Because the command runner supplies stdin, a CmdMox shim can report its
invocation instead of blocking on the parent's terminal. Tests use CmdMox for
the exact argument vector and independent real-process tests for operating
system behaviour; do not rely on CmdMox alone to prove that a real tool works.
Real-process tests and fixture generation use 10-second command deadlines,
below pytest's 30-second timeout, so a stalled child is cleaned up before
pytest stops the test. Real-process tests request the `require_media_tools`
fixture through their marker rather than a collection-time `skipif`, so an
invalid `BEATCUE_REQUIRE_MEDIA_TOOLS` value fails before missing tools can turn
the run into a skip.

Tests for command adapters use CmdMox. Use CmdMox to verify exact command
vectors and to simulate missing binaries, malformed JSON, non-zero exits, and
no-audio media. Do not run CmdMox-backed tests with `-s`; the plugin intercepts
commands through shims on `PATH` and interactive capture can interfere with the
shim protocol.

### CmdMox conventions

The development group pins `cmd-mox==0.3.0b1`. Read the vendored
[docs/cmd-mox-users-guide.md](cmd-mox-users-guide.md) and
[docs/cmd-mox-v0-3-0-migration-guide.md](cmd-mox-v0-3-0-migration-guide.md);
they are generated imports from the release tag, so do not edit them by hand.
Repository-owned provenance, the usage inventory, and the migration assessment
live in [CmdMox adoption record](cmd-mox-adoption.md).

- The pytest plugin is registered once in `tests/conftest.py` with
  `pytest_plugins = ("cmd_mox.pytest_plugin",)`; do not add per-module
  registrations. Tests use the `cmd_mox` fixture and its automatic replay and
  verification lifecycle.
- Import CmdMox names from the public package:
  `from cmd_mox import CmdMox, Invocation, Regex`. Do not import from
  `cmd_mox.controller`, `cmd_mox.command_runner`, `cmd_mox.expectations`, or
  `cmd_mox.ipc.server`.
- Use `with_args()` for exact argument vectors. When one argument is dynamic,
  use `with_matching_args()` with literal strings and the documented comparators
  (`Any`, `Contains`, `IsA`, `Predicate`, `Regex`, `StartsWith`), not
  per-argument lambdas.
- `with_env()` injects variables into the double and rejects conflicting
  caller values; it does not assert that the caller supplied them. To observe
  what the child received, assert on `cmd_mox.journal[...].env`, which records
  the shim's captured environment.
- `Invocation` does not record the working directory. Assert `outcome.cwd` from
  the adapter and verify the real child's directory in
  `tests/test_media_real_process.py`.
- A CmdMox shim's shebang resolves `python3` through `PATH`. Invoke pytest
  through `make test` (or put the worktree's `.venv/bin` first on `PATH`), as
  `scripts/uv_gate.py` does; otherwise a system Python 3.12 can shadow a stdlib
  module and the shim exits 1 (upstream issues #425 and #535).
- Keep real-process tests independent of CmdMox, and keep deliberately
  unmocked execution sites listed in the adoption record.

## Dependency extras

Runtime capability extras are declared in `[project.optional-dependencies]` in
`pyproject.toml`. Development-only tooling is declared in
`[dependency-groups].dev` and installed with:

```bash
uv sync --group dev
```

Install runtime capability extras from a checkout with `uv sync --extra`:

```bash
uv sync --group dev --extra core
uv sync --group dev --extra media
uv sync --group dev --extra editorial
uv sync --group dev --extra models
```

Combine extras by repeating `--extra`, or install every declared extra:

```bash
uv sync --group dev --extra core --extra media
uv sync --group dev --all-extras
```

`core` contains the lightweight runtime libraries used by the CLI, human
output, command execution, and BeatCue JSON. `media`, `editorial`, and `models`
remain optional capability groups.
[ADR 0009](adrs/adr-0009-dependency-extras-and-python-314-markers.md) records
the current dependency policy: use the headless OpenCV and PySceneDetect
distributions for server and CI use, and keep Python 3.14-incompatible optional
packages behind temporary PEP 508 markers until upstream support lands.

Hecate configuration tracks importable module names, not PyPI distribution
names. In particular, `cmd-mox` imports as `cmd_mox`, PySceneDetect imports as
`scenedetect`, OpenCV imports as `cv2`, and OpenTimelineIO imports as
`opentimelineio`. Pillow imports through the `PIL` package root.

## CLI implementation requirements

Cyclopts owns the CLI specification. Keep CLI argument type annotations
available at runtime because command registration resolves type hints.

The root CLI must support:

- `--profile NAME`;
- `--config PATH`;
- `--json`;
- `--no-input`;
- `--plain`;
- `--verbose`.

Planned commands:

- `analyse VIDEO`;
- `inspect VIDEO`;
- `agent-context`;
- `jobs list`, `jobs get`, and `jobs prune`;
- `profile list`, `profile show`, `profile save`, and `profile delete`;
- `feedback add`, `feedback list`, and `feedback send`.

CLI rules:

- Do not prompt unless `--interactive` is explicitly set.
- Emit data to standard output.
- Emit diagnostics, progress, and Rich human output to standard error.
- Support `--json` on every data-returning command.
- Require `--force` for destructive overwrite or deletion behaviour.
- Bound list outputs and expose pagination or limits.
- Enumerate valid values in enum validation errors.
- Keep machine and LLM-facing output clean ASCII unless the selected writer
  explicitly permits source Unicode.

Rich belongs only in the human output adapter. Domain, application, and writer
contracts should not depend on Rich renderables.

## Configuration

Configuration precedence is:

```plaintext
explicit CLI flag > environment variable > profile > config file > default
```

The composition root is responsible for merging configuration and constructing
immutable request objects. Profiles may store reusable analysis settings, model
names, output preferences, and thresholds. They must not store API keys, bearer
tokens, session cookies, OAuth tokens, refresh tokens, or other remote-service
credentials. Remote backend support requires the future roadmap item 6.1
privacy and credentials work before implementation.

Use `BEATCUE_HOME` in tests when profile or job storage needs an isolated
directory.

## Output writers

All writers consume the canonical analysis result. Do not let one writer become
the source of truth for another writer.

Writer expectations:

- BeatCue JSON is the lossless output and should round-trip through the
  selected `msgspec.Struct` schema.
  [ADR 0007](adrs/adr-0007-v1-beatcue-json-schema.md) records this decision;
  implement schema structs at the serialization boundary and map from immutable
  domain values rather than importing writer types into the domain.
- WebVTT contains compact metadata cues with ASCII JSON payloads by default.
- Post-v1 OTIO output should use the OpenTimelineIO library rather than
  handwritten OTIO JSON.
- Human summaries use Rich and do not affect JSON, WebVTT, or OTIO output.

Syrupy snapshots should cover externally visible output contracts. When a
snapshot changes, the pull request should explain whether the change is a
schema update, a formatting update, or a behaviour change.

## Testing strategy

Use the test tool that matches the boundary:

| Boundary                  | Tooling                            |
| ------------------------- | ---------------------------------- |
| Domain invariants         | pytest and Hypothesis              |
| Application orchestration | pytest with injected fake ports    |
| CLI workflows             | pytest-bdd and snapshot assertions |
| Writer contracts          | syrupy snapshots                   |
| External commands         | CmdMox                             |
| Adapter smoke tests       | small generated media fixtures     |

_Table 2: Boundary-specific test tooling._

Do not create standalone roadmap tasks only to add ordinary unit or behavioural
tests. Tests are part of the implementation task. Dedicated end-to-end and
combinatorial suites are appropriate when they cover flag interactions,
multi-adapter workflows, or cross-format contracts.

High-value property-based checks include:

- timestamp normalization;
- cue fusion over sorted, unsorted, overlapping, and empty lists;
- confidence normalization;
- object-track lifecycle invariants, including persistence thresholds, empty
  observation lists, missing detections, and non-finite confidence rejection;
- WebVTT millisecond rounding;
- configuration precedence;
- semantic annotation rejection when deterministic cue evidence is missing.

Use Vidai Mock only for behavioural tests that exercise inference-service
adapters. Pure centroid-association tests should use deterministic observations
and in-memory fakes rather than model simulation.

### Media-tools test tier

Tests that need the real `ffprobe` and `ffmpeg` binaries carry the
`media_tools` pytest marker. `make test-media` runs that tier with
`BEATCUE_REQUIRE_MEDIA_TOOLS=1` and `--strict-markers`, and CI runs it in the
separate `walking-skeleton` job pinned to `ubuntu-24.04`. The tier decision is:

- unset, empty, or `0`: skip a `media_tools` test when either tool is absent;
- `1`: fail when a tool is absent and turn any skipped `media_tools` report
  into a failure;
- any other value: fail with a message naming the accepted values.

The behavioural feature `tests/features/walking_skeleton.feature` has two
`@media_tools` scenarios: one generates a deterministic solid-colour MP4 with
the real `ffmpeg` and asserts a one-cue WebVTT file, and one feeds a non-media
file to the real probe. `tests/test_media_real_process.py` also carries three
`media_tools` real-binary checks for stream selection, display-matrix rotation
dimensions, and end-of-stream exhaustion; the remaining unmarked real-process
tests run under `make test` when the tools are installed. The other scenarios
use CmdMox shims and run everywhere.

The plan's local proof recipe, for a host without FFmpeg, runs the tier on a
committed tree in a rootless container. Use `git archive HEAD` piped into
`podman run --rm -i` with an image that provides `uv`, `git`, `ffmpeg`, and
`make`, then run `uv sync --locked --group dev` and
`BEATCUE_REQUIRE_MEDIA_TOOLS=1 uv run pytest -v -n0 -rs --strict-markers -m media_tools`.
Do not mount the host `.venv` into the container; the archive input keeps the
container isolated from the worktree.

## Quality gates

Prefer Makefile targets over direct tool calls. For Markdown-only changes, run:

```bash
make check-fmt
make markdownlint
make nixie
```

The Markdown and lint gates run `make spelling`. It refreshes the shared
en-GB-oxendict base when newer, regenerates `typos.toml`, and checks maintained
prose with the pinned `typos` release. Put narrow repository-only exceptions in
`typos.local.toml`; never edit the generated configuration by hand.

For Python changes, run the full relevant gate set:

```bash
make check-fmt
make lint
make typecheck
make test
```

The `typecheck` target adds `scripts/` as a first-party module search path.
This matches Python's runtime path when the spelling-policy script imports its
peer modules.

### Linting architecture

BeatCue uses the linting architecture recorded in
[ADR 0004](adrs/adr-0004-two-tier-python-linting.md). The lint gate has four
Python tiers:

1. Ruff runs first from the project virtual environment.
2. Pylint runs second through `uv tool run`, pinned to a PyPy 3.12 interpreter
   and a pinned Pylint release.
3. Hecate checks the `beatcue/` import architecture.
4. Skylos scans the production `beatcue/` package for dead code.

Ruff is the fast, broad gate for style, import hygiene, annotation discipline,
bug patterns, performance hints, docstring policy, and Ruff's own Pylint-style
rules. Pylint is the slower second tier for selected checks that Ruff does not
cover with the same semantics, especially logging format issues, pattern
matching hazards, simplification opportunities, mutation during iteration,
resource handling, and structural complexity limits.

Run the complete lint pipeline with:

```bash
make lint
```

The `lint` target depends on the `.deps` stamp. That stamp refreshes the
`.venv` from `pyproject.toml` only when the environment or dependency
configuration is stale, then runs:

```bash
$(UV_ENV) $(UV) run ruff check
$(PYLINT) $(PYLINT_TARGETS)
$(MAKE) check-architecture
$(MAKE) spelling
$(MAKE) skylos   # df12-skylos check --repository .
```

Use the Makefile target rather than invoking its tools directly. This keeps the
selected interpreter, cache directories, and pinned tool versions consistent
between local development, CI, and review.

Skylos runs through the installed `df12-skylos` command from
[df12-python-lints](https://github.com/leynos/df12-python-lints), provisioned by
`make skylos` at the commit in `DF12_PYTHON_LINTS_SHA` (its `skylos` extra
carries the one Skylos pin) under Python 3.14. Skylos parses source with its
own runtime abstract syntax tree (AST), so the pinned runtime prevents newer
project syntax from creating phantom dead-code findings. The command owns the
invocation, the configuration checks and the exception editor; this repository
keeps only the policy: `[tool.df12_skylos]` (the production roots and the
interpreter) and `[tool.skylos]`. The gate is strict and production-only, so
test references cannot keep production symbols live. Every production module
declares `__all__` naming its public symbols; Skylos treats those names as
live, and unexported unused classes and functions fail the gate. Boundary
package `__init__.py` files keep an empty `__all__`. CI runs the same check
through the shared-actions `df12-skylos` action. Treat a finding as genuine
dead code until a runtime caller is verified, then remove it. For an implicit
runtime caller, first model the boundary with a typed
`[[tool.skylos.dead_code.entrypoints]]` rule. Only when that cannot model the
boundary, record the named exception and its verified caller:

```bash
make skylos-allow SYMBOL=registered_handler \\
  REASON="Loaded by the plugin registry; verified in its contract test"
```

Do not add speculative or bulk allow-list entries. `df12-skylos allow` requires
both a symbol and a reason, refuses wildcards, and records the exception in
`[tool.skylos.whitelist]` in `pyproject.toml` under a lock that is shared with
the other df12 commands.

### Lint Makefile variables

The lint target is configured by these Makefile variables:

- `UV`: defaults to `uv`. This selects the `uv` executable used for
  virtual-environment and tool execution, and the Makefile fails early with a
  clear error if it is unavailable.
- `UV_ENV`: defaults to `UV_CACHE_DIR=.uv-cache UV_TOOL_DIR=.uv-tools`. This
  keeps `uv` cache and tool state local to the checkout.
- `.deps`: records that `uv sync --group dev` has run for the current
  `pyproject.toml` and `.venv`, avoiding an unconditional sync on every
  formatting or lint invocation.
- `PYLINT_PYTHON`: defaults to `pypy@3.12`. This pins the interpreter used for
  the Pylint run to PyPy's Python 3.12 implementation, so a new PyPy release
  cannot change the parsed grammar without a commit.
- `PYLINT_VERSION`: defaults to `4.0.9`. This pins the Pylint release run by
  `uv tool run`.
- `PYLINT_TARGETS`: defaults to `beatcue tests`. This defines the directories
  linted by the Pylint tier.
- `PYLINT`: assembles the complete command used by `make lint`:

  ```sh
  uv tool run --managed-python --python $(PYLINT_PYTHON) \
    --from 'pylint==$(PYLINT_VERSION)' pylint
  ```

- `DF12_PYTHON_LINTS_SHA`: the full commit of `df12-python-lints` that
  provides `df12-skylos`, and with it the Skylos pin.
- `SKYLOS`: the `df12-skylos` command, provisioned through `UV_GATE` from that
  commit with its `skylos` extra under Python 3.14.

Override these variables only when diagnosing the lint toolchain itself. Pull
requests should not depend on local overrides to pass.

### Episodic lint policy

BeatCue imports the Python lint policy from
[Episodic](https://github.com/leynos/episodic) so related df12 Python projects
share one linting posture. The imported policy includes:

- Ruff preview mode and `target-version = "py314"`;
- a broad Ruff `select` list covering Pyflakes, pycodestyle, import sorting,
  pyupgrade, comprehensions, future annotations, tidy imports, type-checking
  imports, pathlib use, TODO hygiene, security checks, datetime handling,
  boolean traps, naming, logging, pytest, returns, performance, docstrings,
  annotations, McCabe complexity, and selected Ruff rules;
- Ruff banned `typing.*` APIs that steer code towards built-in generics,
  `collections.abc`, `contextlib`, `collections`, and `re` runtime types;
- NumPy-style docstrings through Ruff's pydocstyle integration;
- focused Pylint design thresholds and message selection.

When the Episodic policy changes, update BeatCue intentionally rather than
copying blindly. The pull request should explain whether the change tightens
the shared policy, adapts BeatCue to a local constraint, or deliberately
diverges from Episodic.

### `pyproject.toml` lint configuration

The active lint configuration lives in `pyproject.toml`:

- `[tool.ruff]` sets line length, preview mode, and Python target version.
- `[tool.ruff.lint]` defines the selected Ruff rule families and shared
  ignores.
- `[tool.ruff.lint.per-file-ignores]` relaxes assertion, parameter-count,
  magic-value, and method-shape rules for test modules where fixtures and
  behavioural tests need different trade-offs.
- `[tool.ruff.lint.flake8-import-conventions]` and
  `[tool.ruff.lint.flake8-import-conventions.aliases]` require canonical module
  imports and aliases.
- `[tool.ruff.lint.flake8-tidy-imports.banned-api]` rejects deprecated
  `typing.*` spellings in favour of runtime-safe alternatives.
- `[tool.ruff.lint.pydocstyle]`, `[tool.ruff.lint.mccabe]`, and
  `[tool.ruff.lint.pylint]` set docstring style and local complexity limits.
- `[tool.pylint.main]`, `[tool.pylint.design]`, and
  `[tool.pylint."messages control"]` keep Pylint focused on the selected
  second-tier checks. The enabled Pylint messages are grouped by purpose so
  logging, pattern matching, simplification, resource, hygiene, mutation, and
  complexity checks can be reviewed independently.
- `[tool.skylos.gate]` enables strict gate behaviour, while
  `[tool.skylos.whitelist]` records only verified, reasoned false positives.

Use `tee` logs under `/tmp` for gates so long output remains reviewable. Do not
run tests, linters, or format checks in parallel.

With `FORCE_COLOR=1` in the environment, `uv cache dir` prints ANSI colour
codes and `scripts/uv_gate.py` writes them into a bogus ignored cache path
inside the worktree; run every gate as `env -u FORCE_COLOR make …` to avoid
this. The vendored helper is not edited locally; report the hazard upstream.

### Tool versions in CI

Every tool the CI job installs names an exact version, except the OS archive
packages pinned by the runner image label (see the `ffmpeg`/`ffprobe` row). An
unpinned linter is what turned `main` red on 2026-07-30 and kept it red for six
weeks: `uv tool install ty` and `uv tool install ruff` followed upstream, and
the first release carrying a new rule failed a gate nobody had touched.

| Tool                | Where the version lives                                                               |
| ------------------- | ------------------------------------------------------------------------------------- |
| `ruff`              | the `dev` dependency group, resolved in `uv.lock`                                     |
| `ty`                | the `dev` dependency group, resolved in `uv.lock`                                     |
| `mbake`             | `MBAKE_VERSION` in `ci.yml`                                                           |
| `markdownlint-cli2` | the pinned markdownlint-cli2 action SHA in `ci.yml`                                   |
| `mdtablefix`        | the `version` input of the install step in `ci.yml`                                   |
| coverage tooling    | the pinned shared coverage action revision in `ci.yml`                                |
| `typos`             | `TYPOS_VERSION` in the Makefile                                                       |
| `ffmpeg`/`ffprobe`  | Ubuntu 24.04 archive, pinned by `runs-on: ubuntu-24.04` in the `walking-skeleton` job |

`ruff` and `ty` are development dependencies rather than workflow installs, so
one lockfile governs the local gate and the CI gate and dependabot moves both
together. `tests/test_workflow_contract.py` parses `ci.yml` and fails if any
`uv tool install`, `uv pip install` or `npm install -g` names a package without
an exact version. It resolves a version written as `${VERSION}` back to the
value the step's `env` gives it, so a variable holding `latest` fails and a
misspelt variable name fails rather than looking pinned. A moving tag or a
range is not a pin either: `@latest`, `^0.23`, `~0.23.0`, `1.*` and `>=1.1.0`
are each rejected by name in the test. It matches the install commands
themselves, not the surrounding comments, and carries its own mutation check.

### Coverage workflow ownership

Coverage has two workflows, and the split is a contract (concordat's CV-005,
`main-owned-codescene-coverage`), not a convention.
[ADR 0010](adrs/adr-0010-main-owns-coverage-publication.md) records the
decision.

- `ci.yml` measures Cobertura coverage on every pull request with the shared
  `generate-coverage` action (`language: python`, `python-source: ./beatcue`, a
  serial run), `with-ratchet: 'true'` and `publish-artefact: 'false'`. A drop
  against the ratchet baseline fails the pull request. The lane holds no
  CodeScene credential, has no upload step, and never contacts CodeScene.
  `ci.yml` also runs on pushes to `main`, so its coverage step carries
  `if: github.event_name == 'pull_request'`: on a push it would race the
  publisher to write the baseline.
- `coverage-main.yml` runs on every push to `main` and on dispatch. It measures
  the same source with the same action and inputs, after installing `ffmpeg`
  the way `ci.yml` does so the real-process adapter tests run rather than skip
  in the publisher lane. A push to `main` writes the ratchet baseline every
  pull request compares against; a dispatch reads it without advancing it. The
  lane then uploads the report to CodeScene in explicit upload mode. A check
  step reports whether the secret is set by evaluating
  `${{ secrets.CS_ACCESS_TOKEN != '' }}` into its output, and no step holds the
  token in its `env`, because the composite upload action would hand a step
  `env` to its nested artefact-upload and cache steps; the upload step passes
  the secret as its `access-token` input. The check runs earlier in the
  upload's own job, under no default shell, since a step's output is readable
  only there. The upload's `if:` is exactly
  `steps.codescene-token.outputs.available == 'true'` joined by `&&` to
  `github.ref == 'refs/heads/main'` (a dispatch can name any branch, and any
  further conjunct could only narrow, defeat, or invert the upload), and the
  workflow's concurrency group, exactly
  `${{ github.workflow }}-${{ github.ref }}` at every level, never cancels a
  run in progress, so a burst of merges cannot abandon a baseline write. Runs
  for `main` never overlap, and a newer trigger replaces an older pending run
  rather than queueing behind it. GitHub does not promise to start runs in
  trigger order, so this does not guarantee commit order. A manual re-run of an
  older run keeps its SHA and its run id: it republishes that commit's coverage
  to CodeScene, but replaces no ratchet baseline unless the original run saved
  none. The workflow answers exactly a push to `main` and `workflow_dispatch`,
  and the coverage selection both lanes run is pinned in the contract.

One known exception: a Dependabot pull request merged by the automerge workflow
with `GITHUB_TOKEN` fires no push event, so that merge is neither measured nor
uploaded until the next push to `main`; shared-actions #518 tracks the fix.
There is deliberately no `schedule` trigger to paper over it. Likewise, a
dispatch that replaces a pending push uploads the same or a newer commit, but
the ratchet baseline is saved only on a push, so it stays one commit behind
until the next push; shared-actions #518 covers that too.

The reasons are both quiet failures: a pull request from a fork cannot read the
secret, so an upload there is silently skipped, and CodeScene accepts an upload
only for a branch it analyses, which a pull request head is not.

`make test` enforces the split over every workflow a pull request can reach,
following local reusable-workflow calls transitively, and over every other
workflow too, by running `cv005-contracts check`, the shared contract library in
`leynos/shared-actions`, from the full commit named by `CV005_CONTRACTS_REF`
in the Makefile; a fix to the rules is a pin bump. Only the publisher may hold
the token, reach a secret by a computed name, name the CodeScene host, run the
CLI or the uploader, or touch the retired `CODESCENE_CLI_SHA256` variable. The
repository's parameters are in `.github/cv005.toml`: `repository`, and the
publisher's exact `[selection]`, so a change made to the generators and the
uploader together is still a reviewed change. The library's own suite drives
each rule against breaching fixtures. The pull-request surface is seeded by
every event that runs a workflow for a pull request (`pull_request`,
`pull_request_target`, `merge_group`, the two review events, `issue_comment`,
`workflow_run`, and any push not limited to exactly `branches: [main]` or to
tags, where a `branches-ignore` beside `tags` still counts unless it lists
`'**'`), and the push side is followed the same way: a workflow a push starts,
or one it calls, other than the publisher, may run a ratcheted coverage step
only behind `if: github.event_name == 'pull_request'`, so the publisher stays
the baseline's only writer. When adding a workflow, keep CodeScene,
`cs-coverage`, and the token out of it unless it is the publisher; the contract
names the clause a change breaks.

## Dependabot grouping

`.github/dependabot.yml` lists a `shared-actions` group
(`leynos/shared-actions*`) ahead of the wildcard group in the `github-actions`
entry. Keep it first, because Dependabot assigns a dependency to the first
group that matches it. Keep it free of `update-types`: a bump of a
shared-actions pin moves one commit SHA to another and has no semver level, so
a group limited to minor and patch never takes it, and each pinned action would
arrive as its own pull request. The wildcard group keeps its `minor` and
`patch` limit, so third-party action majors still arrive individually.

## Documentation updates

Update documentation in the same change set when implementation changes user
behaviour, public APIs, configuration, output formats, architecture boundaries,
or tooling. Relevant files:

- `docs/users-guide.md` for user workflows and CLI/library usage;
- `docs/developers-guide.md` for architecture, contribution, and tooling
  guidance;
- `docs/beatcue-technical-design.md` for design-level decisions;
- `docs/roadmap.md` for planned delivery sequence and completion status;
- `README.md` for high-level orientation and links.

Follow `docs/documentation-style-guide.md`: British English with Oxford
spelling, sentence-case headings, wrapped prose, language identifiers on fenced
code blocks, and Mermaid validation where diagrams are present.

## Running uv through the helper

Every `uv` call in the Makefile except the spelling builder's goes through
`scripts/uv_gate.py`, a copy of the helper in
[shared-actions](https://github.com/leynos/shared-actions/tree/main/uv_gate).
It cleans the environment, uses the global uv cache, runs offline first, and
goes online at most once, only when uv proves a cache entry, a managed Python
or a Git source is missing. The copy is vendored byte for byte and is never
edited in place: the concordat `uv-gate-baseline` rule audits its digest, so
the repository's file-length and scripting-stack conventions do not apply to
it, and Ruff excludes it. `make prepare` installs the locked environment, and
every gate that runs the project depends on it. A caller's `UV=/path/to/uv` is
honoured by putting that uv's directory on `PATH`, so the executable must be
named `uv`. A Git-sourced tool that is not cached yet needs uv 0.11.28 or
newer; with an older uv, running the tool once with `uvx` warms the cache. The
one exception is `make spelling`, which runs `uv tool run` directly: the
concordat `spelling-config-baseline` rule requires the builder at a release
tag, which the helper's SHA-only pin check refuses, so that call does not get
the helper's environment cleaning or offline-first policy. `uv.lock` changes
only through a manual `uv lock`; the gates never change it.

## YAML lint

`make lint` runs `make yamllint` and `make actionlint` as prerequisites.
`make yamllint` runs `yamllint --strict` over every tracked `.yml` and `.yaml`
file, reading `.yamllint.yml`, which extends the estate base
`.yamllint-estate.yml` (a verbatim copy of the concordat canon; do not edit
it). The base ignores Helm chart templates (`**/charts/**/templates/`), so a
tracked file there is passed to yamllint but not checked, and a local `ignore`
in `.yamllint.yml` replaces that entry rather than adding to it. Run it from
the repository root, because yamllint resolves `extends` against the current
directory. `make actionlint` checks the GitHub Actions workflows, accepting the
runner labels in `.github/actionlint.yaml`, and runs ShellCheck over their Bash
and `sh` `run:` scripts when it is on `PATH` (it skips PowerShell steps).

Install the tools locally at the versions CI uses:
`uv tool install yamllint==1.38.0`, and the `actionlint` 1.7.12 and
`shellcheck` 0.11.0 release binaries (a package manager's builds can differ and
change what the lint reports). CI installs the same pinned versions with the
`install-yaml-lint` action of `leynos/shared-actions` before it runs
`make lint`. The `YAMLLINT` and `ACTIONLINT` variables name the commands when
they are not on `PATH`.
