"""`ffprobe`-backed implementation of the domain ``MediaProbe`` port.

The probe runs `ffprobe -of json` through the command runner and parses the
JSON document from **standard output only**. Standard error is diagnostic text
that ffmpeg tools write freely, including the banner and codec chatter, so it
is never treated as data. A non-zero exit, an unparseable document, or a
document missing the required fields all become a :class:`MediaProbeError`
carrying the underlying command outcome.

The adapter also records the two identities the design asks for in provenance:
the catalogued program name and the executable path actually executed.
"""

from __future__ import annotations

import json
import math
import typing as typ

from beatcue.domain.command_errors import CommandError
from beatcue.domain.media import MediaStreamKind, ProbedMedia, ProbedStream
from beatcue.domain.media_errors import (
    FailureDetail,
    MediaFailure,
    MediaProbeError,
)
from beatcue.domain.ports import CommandOutcome, CommandRequest, CommandRunner

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

DEFAULT_PROBE_TIMEOUT_SECONDS = 30.0
PROGRAM = "ffprobe"

# Ruff's formatter targets Python 3.14 and writes PEP 758's unparenthesized
# ``except A, B:``. The docstring-coverage gate parses this package with its own
# Python 3.13 interpreter, so the tuple is named instead: the same meaning, and
# still valid for every tool in the gate.
# `int(inf)` raises OverflowError for an out-of-range numeric value,
# which is as malformed as a non-numeric one.
_CONVERSION_ERRORS = (TypeError, ValueError, OverflowError)

_STREAM_KINDS = {
    "video": MediaStreamKind.VIDEO,
    "audio": MediaStreamKind.AUDIO,
}


class FfprobeMediaProbe:
    """Describe media by running `ffprobe -of json` through a command runner."""

    def __init__(
        self,
        runner: CommandRunner,
        *,
        timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS,
    ) -> None:
        """Create a probe over a command runner.

        Parameters
        ----------
        runner:
            The command runner every probe invocation goes through.
        timeout_seconds:
            The explicit deadline for one probe. Probing is metadata-only, so
            a generous but finite bound is right; an unset deadline is not.
        """
        self._runner = runner
        self._timeout = timeout_seconds

    def probe(self, source: pathlib.Path) -> ProbedMedia:
        """Return the media metadata for ``source``.

        Parameters
        ----------
        source:
            The local media path to probe.

        Returns
        -------
        ProbedMedia
            Duration, format name, and the streams `ffprobe` reported.

        Raises
        ------
        MediaProbeError
            If `ffprobe` is missing, exits non-zero, or reports a document
            BeatCue cannot interpret.

        Examples
        --------
        >>> probe = FfprobeMediaProbe(runner)  # doctest: +SKIP
        >>> probe.probe(Path("clip.mp4")).duration_seconds > 0  # doctest: +SKIP
        True
        """
        outcome = _run(self._runner, _request(source, self._timeout))
        if not outcome.succeeded:
            raise MediaProbeError(
                MediaFailure.EXIT_NON_ZERO,
                FailureDetail(PROGRAM, source=source, outcome=outcome),
            )
        return _parse(source, outcome)


def _request(source: pathlib.Path, timeout_seconds: float) -> CommandRequest:
    """Return the probe request, pinned to the documented JSON output mode."""
    return CommandRequest(
        program=PROGRAM,
        argv=(
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(source),
        ),
        timeout_seconds=timeout_seconds,
    )


def _run(runner: CommandRunner, request: CommandRequest) -> CommandOutcome:
    """Run a probe command, converting a command failure into a probe error."""
    try:
        return runner.run(request)
    except CommandError as exc:
        raise MediaProbeError(
            MediaFailure.COMMAND,
            FailureDetail(PROGRAM, reason=str(exc), cause=exc),
        ) from exc


def _parse(source: pathlib.Path, outcome: CommandOutcome) -> ProbedMedia:
    """Parse a successful `ffprobe` JSON document from stdout.

    Raises
    ------
    MediaProbeError
        If the document is not JSON or lacks the fields BeatCue requires.
    """
    document = _document(source, outcome)
    format_section = _section(document, "format")
    streams_section = _entries(document, "streams")
    duration = _duration(format_section, source, outcome)
    return ProbedMedia(
        source_path=source,
        duration_seconds=duration,
        streams=tuple(_stream(entry, source, outcome) for entry in streams_section),
        format_name=str(format_section.get("format_name", "")),
    )


def _section(
    document: cabc.Mapping[str, object], key: str
) -> cabc.Mapping[str, object]:
    """Return a nested object section, or an empty mapping when absent."""
    value = document.get(key)
    return (
        typ.cast("cabc.Mapping[str, object]", value) if isinstance(value, dict) else {}
    )


def _entries(
    document: cabc.Mapping[str, object], key: str
) -> tuple[cabc.Mapping[str, object], ...]:
    """Return a list section's object entries, ignoring anything else."""
    value = document.get(key)
    if not isinstance(value, list):
        return ()
    return tuple(
        typ.cast("cabc.Mapping[str, object]", entry)
        for entry in value
        if isinstance(entry, dict)
    )


def _document(
    source: pathlib.Path, outcome: CommandOutcome
) -> cabc.Mapping[str, object]:
    """Return the parsed JSON object, or raise a probe error."""
    try:
        document = json.loads(outcome.stdout)
    except json.JSONDecodeError as exc:
        raise MediaProbeError(
            MediaFailure.MALFORMED_JSON,
            FailureDetail(PROGRAM, source=source, outcome=outcome, cause=exc),
        ) from exc
    if not isinstance(document, dict):
        raise MediaProbeError(
            MediaFailure.NON_OBJECT_DOCUMENT,
            FailureDetail(PROGRAM, source=source, outcome=outcome),
        )
    return typ.cast("cabc.Mapping[str, object]", document)


def parse_duration(value: object) -> float:
    """Validate one probed duration value.

    A probed duration must be finite and strictly positive, because every later
    cue range is bounded by it. This pure helper is the one place that decides
    that, so the property tests can exercise it over the whole input space.

    Parameters
    ----------
    value:
        The raw ``duration`` value from `ffprobe`, a string in JSON.

    Returns
    -------
    float
        The validated duration in seconds.

    Raises
    ------
    ValueError
        If the value is missing, unparseable, non-finite, or not positive.

    Examples
    --------
    >>> parse_duration("12.5")
    12.5
    >>> parse_duration("0")
    Traceback (most recent call last):
    ...
    ValueError: duration must be finite and positive, got 0.0
    """
    try:
        duration = float(typ.cast("str", value))
    except (TypeError, ValueError) as exc:
        msg = f"duration is not a number: {value!r}"
        raise ValueError(msg) from exc
    if not math.isfinite(duration) or duration <= 0:
        msg = f"duration must be finite and positive, got {duration!r}"
        raise ValueError(msg)
    return duration


def _duration(
    format_section: cabc.Mapping[str, object],
    source: pathlib.Path,
    outcome: CommandOutcome,
) -> float:
    """Return the container duration, or raise a probe error."""
    try:
        return parse_duration(format_section.get("duration"))
    except ValueError as exc:
        failure = (
            MediaFailure.MISSING_DURATION
            if "not a number" in str(exc)
            else MediaFailure.NON_POSITIVE_DURATION
        )
        raise MediaProbeError(
            failure,
            FailureDetail(PROGRAM, source=source, outcome=outcome, cause=exc),
        ) from exc


def _stream(
    entry: cabc.Mapping[str, object],
    source: pathlib.Path,
    outcome: CommandOutcome,
) -> ProbedStream:
    """Convert one `ffprobe` stream entry to a domain value.

    A stream index that is not an integer is a malformed document, so it
    becomes a structured probe error carrying the command outcome rather than
    a bare `ValueError` escaping to the caller.
    """
    codec_type = str(entry.get("codec_type", ""))
    return ProbedStream(
        stream_index=_stream_index(entry, source, outcome),
        kind=_STREAM_KINDS.get(codec_type, MediaStreamKind.OTHER),
        codec_name=str(entry.get("codec_name", "")),
        duration_seconds=_optional_float(entry.get("duration")),
        width=_optional_int(entry.get("width")),
        height=_optional_int(entry.get("height")),
        sample_rate_hz=_optional_int(entry.get("sample_rate")),
    )


def _stream_index(
    entry: cabc.Mapping[str, object],
    source: pathlib.Path,
    outcome: CommandOutcome,
) -> int:
    """Return the stream index, or raise a structured probe error."""
    try:
        return int(typ.cast("int", entry.get("index")))
    except _CONVERSION_ERRORS as exc:
        raise MediaProbeError(
            MediaFailure.MALFORMED_STREAM,
            FailureDetail(PROGRAM, source=source, outcome=outcome, cause=exc),
        ) from exc


def _optional_float(value: object) -> float | None:
    """Convert ``value`` to a float, or ``None`` when it is absent or invalid."""
    try:
        return float(typ.cast("str", value))
    except _CONVERSION_ERRORS:
        return None


def _optional_int(value: object) -> int | None:
    """Convert ``value`` to an int, or ``None`` when it is absent or invalid."""
    try:
        return int(typ.cast("int", value))
    except _CONVERSION_ERRORS:
        return None
