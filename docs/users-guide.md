# BeatCue users' guide

BeatCue is a Python package and planned command-line interface (CLI) for
extracting machine-readable timing cues from video files. The design targets
WebVTT metadata cues, BeatCue JSON, and OpenTimelineIO (OTIO) markers for
editorial and automation workflows.

The current repository contains the package skeleton, technical design, and
roadmap. The video-analysis CLI described below is the intended user contract
for implementation work, not a claim that every command is already available.
The v1 target is deterministic analysis of single-scene or single-shot videos.
Semantic annotation, object tracking, and OTIO marker enrichment are planned
post-v1 extensions. [ADR 0008](adrs/adr-0008-v1-object-tracking-boundary.md)
records the object-tracking boundary for later implementation work, but
tracking is not available in the current package skeleton.

## Current package smoke check

Install the development environment from the repository root:

```bash
uv sync --group dev
```

Run the current package smoke check:

```bash
uv run python -c "from beatcue import hello; print(hello())"
```

Expected output:

```text
hello from Python
```

This confirms that the editable package can be imported. It does not perform
video analysis yet.

An internal walking skeleton now proves video probing, single-frame sampling,
and WebVTT writing through the package's boundaries. No user command is
available for it yet; the planned commands will need `ffprobe` and `ffmpeg` on
`PATH`. WebVTT publication is atomic: publication is the commit point, and a
failure to remove the temporary file after publication warns without undoing
the published output.

## Optional dependency groups

BeatCue declares optional dependency groups for planned runtime capabilities.
From a checkout, install them with `uv sync --extra`:

```bash
uv sync --extra core
uv sync --extra media
uv sync --extra editorial
uv sync --extra models
```

Combine extras by repeating `--extra`, or install every declared extra:

```bash
uv sync --extra core --extra media
uv sync --all-extras
```

The groups are:

- `core`: CLI, human output, command execution, and BeatCue JSON dependencies.
- `media`: deterministic media analysis dependencies.
- `editorial`: planned OpenTimelineIO marker-writing dependencies.
- `models`: planned local-only model adapter dependencies.

Some optional packages are temporarily marker-gated on Python 3.14 while
upstream wheel support catches up. Missing optional packages are expected to be
reported as capability errors when the corresponding feature is implemented,
not as import-time crashes.

## Development architecture check

Contributors can verify the package import boundaries with:

```bash
make check-architecture
```

The command runs Hecate against the configured BeatCue policy and prints:

```text
hecate: architecture check passed
```

This development check does not change the planned video-analysis library API
or user-facing CLI contract.

## Planned library API

The library API will let callers analyse a video without importing the CLI,
Rich rendering, or filesystem-specific command code. Library callers should use
application services and immutable request objects rather than reaching into
adapters directly.

The planned shape is:

```python
from pathlib import Path

from beatcue import analyse_video
from beatcue.domain import AnalysisRequest

request = AnalysisRequest(
    input_path=Path("input.mp4"),
    webvtt_path=Path("cues.vtt"),
    json_path=Path("cues.json"),
    sample_fps=4.0,
)

result = analyse_video(request)

for cue in result.cues:
    print(cue.kind, cue.time.start_seconds, cue.time.end_seconds)
```

The returned analysis result is the canonical representation. Writers derive
WebVTT, BeatCue JSON, and OTIO from that result, so output formats stay
consistent.

## Planned CLI usage

The primary command will be `beatcue analyse`:

```bash
beatcue analyse input.mp4 \
  --out cues.vtt \
  --json-out cues.json \
  --sample-fps 4
```

For automation, use `--json` to keep standard output machine-readable:

```bash
beatcue analyse input.mp4 --json --json-out cues.json --out cues.vtt
```

Human summaries and progress output use Rich and go to standard error. JSON
data goes to standard output or explicit output files.

### Inspecting media

Use `inspect` before analysis when a workflow needs stream metadata or a clear
compatibility check:

```bash
beatcue inspect input.mp4 --json
```

The command will report duration, streams, frame rate, dimensions, time base,
and dependency diagnostics.

### Agent context

Use `agent-context` when a script or agent needs the command surface in a
versioned, parseable form:

```bash
beatcue agent-context
```

The response will include commands, flags, enum values, profiles, output
formats, delivery schemes, and exit codes.

## Output formats

BeatCue writes each output from the same canonical analysis result. BeatCue
JSON and WebVTT are v1 outputs. OTIO is planned as post-v1 editorial enrichment.

| Format       | Purpose                                                                                                            |
| ------------ | ------------------------------------------------------------------------------------------------------------------ |
| BeatCue JSON | Lossless analysis output with media metadata, cues, feature summaries, diagnostics, configuration, and provenance. |
| WebVTT       | Time-aligned metadata cues for playback, web tooling, and downstream automation.                                   |
| OTIO         | Editorial timeline markers for tools that consume OpenTimelineIO.                                                  |

_Table 1: Planned output formats._

WebVTT payloads use compact JSON:

```vtt
WEBVTT

NOTE Generated by BeatCue

00:00:03.240 --> 00:00:03.320
{"id":"cue_000001","kind":"cut","label":"Hard cut","confidence":0.93}
```

BeatCue JSON keeps richer data such as features, object observations, semantic
annotations, and model provenance. Its planned v1 schema is based on
`msgspec.Struct`, as recorded in
[ADR 0007](adrs/adr-0007-v1-beatcue-json-schema.md). This is a contract for the
future writer implementation; the current repository does not yet provide the
serializer.

## Configuration

Configuration precedence is:

```plaintext
explicit CLI flag > environment variable > profile > config file > default
```

A minimal planned configuration file looks like:

```toml
[analysis]
sample_fps = 4.0
min_cue_duration_s = 0.08
merge_tolerance_s = 0.15
include_series = false

[outputs]
webvtt = true
json = true
otio = false
```

Profiles will store reusable analysis settings without storing secrets:

```bash
beatcue profile save trailer-review --sample-fps 4 --out cues.vtt
beatcue analyse input.mp4 --profile trailer-review
```

## Common workflows

### Generate deterministic cue sheets

Use deterministic analysis when a workflow needs repeatable timing cues without
semantic model dependencies:

```bash
beatcue analyse input.mp4 --out cues.vtt --json-out cues.json
```

This workflow uses colour, motion, audio, and scene features.

BeatCue v1 runs local analysis only. Remote model execution is not available
yet, and profiles are not a place to store API keys or remote-service
credentials. The local-only policy is recorded in
[ADR 0006](adrs/adr-0006-v1-local-only-model-and-privacy-policy.md).

## Planned post-v1 workflows

The workflows below are illustrative post-v1 examples. They are not available
in the deterministic v1 command set.

### Planned post-v1: Add semantic annotations

Semantic annotations will attach captions to existing timing cues when a
workflow needs model-backed descriptions:

```bash
beatcue analyse input.mp4 \
  --out cues.vtt \
  --json-out cues.json \
  --caption-model Qwen/Qwen2.5-VL-7B-Instruct
```

Captions will annotate deterministic timing cues. They will not create timing
cues by themselves.

Planned model-backed workflows still follow the v1 privacy policy until a later
design explicitly changes it. A remote model name or backend requested before a
matching configured capability exists should fail clearly before inference
rather than silently calling a remote service.

### Planned post-v1: Recover long-running analysis

The `--wait` flag will let a script block until analysis completes:

```bash
beatcue analyse input.mp4 --json-out cues.json --wait
```

If the process is interrupted, the job ledger will let users inspect recent
work once the planned job commands are implemented:

```bash
beatcue jobs list --json
beatcue jobs get job_123 --json
```

### Planned post-v1: Deliver outputs to a file

The `--deliver=file:<path>` option will support explicit delivery targets:

```bash
beatcue analyse input.mp4 --json --deliver=file:analysis-result.json
```

Unsupported delivery schemes will fail with an error that lists accepted
schemes once delivery adapters are implemented.

## Failure behaviour

BeatCue should fail before side effects when required dependencies or inputs
are unavailable. Planned failure behaviour includes:

- missing `ffprobe` or `ffmpeg` produces a structured dependency error;
- unsupported media produces a validation error with command diagnostics;
- no-audio media still emits visual cues and records a diagnostic;
- existing output files are not overwritten unless `--force` is set;
- invalid model output records diagnostics and does not create cues;
- requested remote model backends that are not configured fail before
  inference with a capability error.

## Related documents

- [Technical design](beatcue-technical-design.md) defines the architecture,
  ports, output contracts, and failure modes.
- [ADR 0006](adrs/adr-0006-v1-local-only-model-and-privacy-policy.md) records
  the v1 local-only model and privacy policy.
- [Roadmap](roadmap.md) breaks the design into review-sized delivery tasks.
- [Developer guide](developers-guide.md) explains repository boundaries,
  tooling, and implementation rules.
