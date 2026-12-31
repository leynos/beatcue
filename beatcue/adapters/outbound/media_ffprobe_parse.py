"""Pure parsing helpers for `ffprobe` JSON documents.

These functions contain no process or Cuprum dependency, so every mapping
rule can be tested directly. The adapter in ``media_ffprobe.py`` calls them
after a successful command run.
"""

from __future__ import annotations

import json
import math
import typing as typ

from beatcue.domain.media import MediaStreamKind, ProbedMedia, ProbedStream
from beatcue.domain.media_errors import (
    FailureDetail,
    MediaFailure,
    MediaProbeError,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

    from beatcue.domain.ports import CommandOutcome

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


__all__ = [
    "parse_duration",
    "parse_ffprobe_document",
    "parse_frame_rate",
]


def parse_ffprobe_document(
    text: str,
    source: pathlib.Path,
    *,
    outcome: CommandOutcome | None = None,
) -> ProbedMedia:
    """Parse one `ffprobe` JSON document without running a command.

    Parameters
    ----------
    text:
        The JSON document printed to standard output.
    source:
        The source path recorded on errors and on the returned value.
    outcome:
        The failed command outcome to attach to errors, when one exists.

    Returns
    -------
    ProbedMedia
        The parsed, validated probe result.

    Raises
    ------
    MediaProbeError
        If the document is malformed or lacks usable video metadata.

    Examples
    --------
    >>> from pathlib import Path
    >>> text = (
    ...     '{"streams": [{"index": 0, "codec_type": "video",'
    ...     ' "width": 2, "height": 2, "avg_frame_rate": "1/1"}],'
    ...     ' "format": {"duration": "1"}}'
    ... )
    >>> parse_ffprobe_document(text, Path("a.mp4")).duration_seconds
    1.0
    """
    return _parse_document(source, text, outcome)


def _parse_document(
    source: pathlib.Path, text: str, outcome: CommandOutcome | None
) -> ProbedMedia:
    """Parse ``text`` and attach ``outcome`` to every error it may raise."""
    document = _document(source, text, outcome)
    format_section = _section(document, "format")
    streams_section = _entries(document, "streams")
    streams = tuple(_stream(entry, source, outcome) for entry in streams_section)
    duration = _duration(format_section, streams, source, outcome)
    probed = ProbedMedia(
        source_path=source,
        duration_seconds=duration,
        streams=streams,
        format_name=str(format_section.get("format_name", "")),
    )
    _require_usable_video(probed, source, outcome)
    return probed


def _require_usable_video(
    probed: ProbedMedia,
    source: pathlib.Path,
    outcome: CommandOutcome | None,
) -> None:
    """Require a video stream with usable timing and dimensions."""
    video = probed.video_stream
    if video is None:
        _reject_video(MediaFailure.NO_VIDEO_STREAM, source, outcome)
    if video.fps is None:
        _reject_video(MediaFailure.MISSING_FRAME_RATE, source, outcome)
    if not math.isfinite(video.fps) or video.fps <= 0:
        _reject_video(MediaFailure.MISSING_FRAME_RATE, source, outcome)
    if not _has_dimensions(video.width, video.height):
        _reject_video(MediaFailure.MISSING_DIMENSIONS, source, outcome)


def _has_dimensions(width: int | None, height: int | None) -> bool:
    """Return whether both dimensions are present and strictly positive."""
    if width is None or height is None:
        return False
    return width > 0 and height > 0


def _reject_video(
    failure: MediaFailure,
    source: pathlib.Path,
    outcome: CommandOutcome | None,
) -> typ.NoReturn:
    """Raise a probe error for an unusable video stream."""
    raise MediaProbeError(
        failure, FailureDetail(PROGRAM, source=source, outcome=outcome)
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
    source: pathlib.Path, text: str, outcome: CommandOutcome | None
) -> cabc.Mapping[str, object]:
    """Return the parsed JSON object, or raise a probe error."""
    try:
        document = json.loads(text)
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
    streams: tuple[ProbedStream, ...],
    source: pathlib.Path,
    outcome: CommandOutcome | None,
) -> float:
    """Return the container duration, falling back to the video stream."""
    try:
        return parse_duration(format_section.get("duration"))
    except ValueError as exc:
        video = next(
            (
                stream
                for stream in streams
                if stream.kind is MediaStreamKind.VIDEO and not stream.attached_pic
            ),
            None,
        )
        if video is not None and video.duration_seconds is not None:
            try:
                return parse_duration(video.duration_seconds)
            except ValueError:
                pass
        failure = (
            MediaFailure.MISSING_DURATION
            if "not a number" in str(exc)
            else MediaFailure.NON_POSITIVE_DURATION
        )
        raise MediaProbeError(
            failure,
            FailureDetail(PROGRAM, source=source, outcome=outcome, cause=exc),
        ) from exc


def _fraction_parts(text: str) -> tuple[int, int]:
    """Split an ``ffprobe`` rational into its integer numerator and denominator."""
    numerator_text, separator, denominator_text = text.partition("/")
    if not separator:
        msg = f"frame rate is not a fraction: {text!r}"
        raise ValueError(msg)
    try:
        return int(numerator_text), int(denominator_text)
    except ValueError as exc:
        msg = f"frame rate is not a fraction: {text!r}"
        raise ValueError(msg) from exc


def _positive_rate(text: str, numerator: int, denominator: int) -> float:
    """Turn a parsed rational into a validated positive frame rate."""
    try:
        rate = numerator / denominator
    except ZeroDivisionError as exc:
        msg = f"frame rate must be finite and positive, got {text!r}"
        raise ValueError(msg) from exc
    if numerator <= 0:
        msg = f"frame rate must be finite and positive, got {text!r}"
        raise ValueError(msg)
    if not math.isfinite(rate) or rate <= 0:
        msg = f"frame rate must be finite and positive, got {text!r}"
        raise ValueError(msg)
    return rate


def parse_frame_rate(text: object) -> float:
    """Parse one `ffprobe` rational frame-rate string.

    Parameters
    ----------
    text:
        A rate such as ``"30000/1001"`` or ``"4/1"``.

    Returns
    -------
    float
        The finite, strictly positive frame rate in frames per second.

    Raises
    ------
    ValueError
        If the value is missing, malformed, zero, or non-finite.

    Examples
    --------
    >>> parse_frame_rate("4/1")
    4.0
    """
    if not isinstance(text, str) or text in {"", "N/A"}:
        msg = f"frame rate is not a fraction: {text!r}"
        raise ValueError(msg)
    numerator, denominator = _fraction_parts(text)
    return _positive_rate(text, numerator, denominator)


def _frame_rate(entry: cabc.Mapping[str, object]) -> float | None:
    """Return the stream's average frame rate, falling back to r_frame_rate."""
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            return parse_frame_rate(entry.get(key))
        except ValueError:
            continue
    return None


def _stream(
    entry: cabc.Mapping[str, object],
    source: pathlib.Path,
    outcome: CommandOutcome | None,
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
        fps=_frame_rate(entry),
        attached_pic=_attached_pic(entry),
    )


def _attached_pic(entry: cabc.Mapping[str, object]) -> bool:
    """Return whether a stream is an attached cover-art picture."""
    disposition = entry.get("disposition")
    if not isinstance(disposition, dict):
        return False
    value = typ.cast("dict[str, object]", disposition).get("attached_pic", 0)
    try:
        return int(typ.cast("int", value)) != 0
    except _CONVERSION_ERRORS:
        return False


def _stream_index(
    entry: cabc.Mapping[str, object],
    source: pathlib.Path,
    outcome: CommandOutcome | None,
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
