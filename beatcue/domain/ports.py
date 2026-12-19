"""Domain-owned driven ports for BeatCue's infrastructure boundaries.

The ports in this module are *structural* protocols: adapters implement them
without importing this module, and the application layer depends only on the
protocols. Every value crossing a port boundary is a domain-owned type, so no
Cuprum result, NumPy array, or OpenCV frame reaches the application layer.

The command-execution port is deliberately narrow. It accepts an already
approved program, an argument vector, and the execution policy for one run; it
returns a single :class:`CommandOutcome` describing what happened. It never
accepts a shell string, and it never leaves the timeout optional.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

    from beatcue.domain.cues import AnalysisResult
    from beatcue.domain.media import FrameSample, MediaMetadata, ProbedMedia


__all__ = [
    "AudioExtraction",
    "AudioExtractor",
    "BytesCommandOutcome",
    "CommandOutcome",
    "CommandRequest",
    "CommandRunner",
    "CueWriter",
    "FrameSampler",
    "MediaProbe",
    "OutputTarget",
    "WriteResult",
]


class CommandOutcome(typ.NamedTuple):
    """The recorded result of one approved external command.

    The fields are exactly what the technical design requires the command
    runner to record: executable identity, argument vector, working directory,
    environment overlay *keys*, timeout, exit code, and the captured streams.
    """

    program: str
    argv: tuple[str, ...]
    cwd: pathlib.Path | None
    environment_keys: tuple[str, ...]
    timeout_seconds: float
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    resolved_path: str | None

    @property
    def succeeded(self) -> bool:
        """Whether the child exited with status zero."""
        return self.exit_code == 0


class BytesCommandOutcome(typ.NamedTuple):
    """The recorded result of one byte-exact external command.

    Audio and frame payloads are not text; decoding them would corrupt every
    byte outside UTF-8's range. This outcome carries the child's own bytes
    alongside the same recording fields as :class:`CommandOutcome`.
    """

    program: str
    argv: tuple[str, ...]
    cwd: pathlib.Path | None
    environment_keys: tuple[str, ...]
    timeout_seconds: float
    exit_code: int
    stdout: bytes
    stderr: bytes
    duration_seconds: float
    resolved_path: str | None

    @property
    def succeeded(self) -> bool:
        """Whether the child exited with status zero."""
        return self.exit_code == 0


class CommandRequest(typ.NamedTuple):
    """One fully specified, policy-bearing command invocation.

    A request is always a program plus an argument *vector*. There is no shell
    string form, so quoting, globbing, and pipelines are never interpreted by
    an intermediate shell.

    Examples
    --------
    >>> request = CommandRequest("ffprobe", ("-version",), 5.0)
    >>> request.argv
    ('-version',)
    """

    program: str
    argv: tuple[str, ...]
    timeout_seconds: float
    cwd: pathlib.Path | None = None
    environment: cabc.Mapping[str, str] | None = None
    stdin_text: str | None = None


class CommandRunner(typ.Protocol):
    """Execute an approved external command and record what happened.

    An implementation must:

    - refuse anything that is not a catalogued program;
    - enforce an explicit, positive timeout on every run;
    - record executable identity, argv, working directory, environment overlay
      keys (never values), timeout, exit code, and captured streams;
    - translate a missing executable before any side effect.
    """

    def run(self, request: CommandRequest) -> CommandOutcome:
        """Run ``request`` to completion and return its recorded outcome.

        Raises
        ------
        beatcue.domain.command_errors.UnapprovedProgramError
            If the program is not in the approved catalogue.
        beatcue.domain.command_errors.ExecutableNotFoundError
            If the approved program is not installed.
        beatcue.domain.command_errors.CommandSpawnError
            If the process could not be started for another reason.
        beatcue.domain.command_errors.CommandTimeoutError
            If the deadline expired; partial output is carried on the error.
        """
        ...

    def run_bytes(self, request: CommandRequest) -> BytesCommandOutcome:
        """Run ``request`` and return its byte-exact outcome.

        Raises the same errors as :meth:`run`.
        """
        ...


class MediaProbe(typ.Protocol):
    """Return the media facts BeatCue needs from one source path."""

    def probe(self, source: pathlib.Path) -> ProbedMedia | MediaMetadata:
        """Describe ``source``.

        Raises
        ------
        beatcue.domain.media_errors.MediaProbeError
            If the tool is missing, fails, or returns an unusable document.
        """
        ...


class AudioExtraction(typ.NamedTuple):
    """Where extracted audio landed and what it contains.

    Delivery is explicit rather than implied: a caller that receives a path
    owns the file, while a caller that receives bytes owns only the payload.
    An extraction that found no audio stream reports ``has_audio`` false and
    carries neither a path nor a payload; that is a diagnostic, not a failure.
    """

    path: pathlib.Path | None
    payload: bytes | None
    sample_rate_hz: int
    channels: int
    sample_format: str
    has_audio: bool = True


class AudioExtractor(typ.Protocol):
    """Extract normalized mono audio, or report that none is present."""

    def extract_to_file(
        self, source: pathlib.Path, destination: pathlib.Path
    ) -> AudioExtraction:
        """Write normalized mono audio to ``destination`` atomically.

        Raises
        ------
        beatcue.domain.media_errors.AudioExtractionError
            If the tool is missing or fails for a reason other than absent
            audio. Absent audio is reported as ``AudioExtraction(has_audio=False)``.
        """
        ...

    def extract_to_bytes(self, source: pathlib.Path) -> AudioExtraction:
        """Return normalized mono audio as raw PCM bytes.

        Raises
        ------
        beatcue.domain.media_errors.AudioExtractionError
            If the tool is missing or fails for a reason other than absent
            audio.
        """
        ...


class FrameSampler(typ.Protocol):
    """Produce sampled frames and timestamps from a video source."""

    def sample(
        self, source: pathlib.Path, *, sample_fps: float
    ) -> cabc.Iterable[FrameSample]:
        """Yield frames sampled at ``sample_fps`` from ``source``.

        Raises
        ------
        beatcue.domain.errors.FrameSamplingError
            If sampling fails or exceeds its frame budget.
        """
        ...


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class OutputTarget:
    """Where a writer publishes its output and whether replacement is allowed."""

    path: pathlib.Path
    overwrite: bool = False


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class WriteResult:
    """The published output path and the number of cues written."""

    path: pathlib.Path
    cue_count: int


class CueWriter(typ.Protocol):
    """Write one analysis result to a target output."""

    def write(self, result: AnalysisResult, target: OutputTarget) -> WriteResult:
        """Publish ``result`` to ``target``.

        Raises
        ------
        beatcue.domain.errors.OutputExistsError
            If the target exists and overwriting is not allowed.
        """
        ...
