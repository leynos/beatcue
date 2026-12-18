"""Domain-owned failure types for media probing and audio extraction.

Each failure names *what* went wrong structurally, so the message is built in
one place and callers can branch on the failure kind without parsing text.
The failed command outcome travels with the error whenever the command ran, so
the application layer can build a diagnostic without re-running the tool.

These types live in the domain so the ``MediaProbe`` and ``AudioExtractor``
ports can raise them without leaking an adapter-owned type across the
boundary. Adapters construct them; application code catches them.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import typing as typ

from beatcue.domain.errors import InputMediaError

if typ.TYPE_CHECKING:
    import pathlib

    from beatcue.domain.ports import CommandOutcome


__all__ = [
    "AudioExtractionError",
    "FailureDetail",
    "MediaAdapterError",
    "MediaFailure",
    "MediaProbeError",
]

_MAX_STDERR_TAIL_CHARS = 2_000


@dc.dataclass(frozen=True, slots=True)
class FailureDetail:
    """Where a media command failed, and what to chain.

    Grouping the command context keeps the error constructor's keyword
    surface small while preserving ``raise ... from ...`` lineage.
    """

    program: str
    source: pathlib.Path | None = None
    outcome: CommandOutcome | None = None
    reason: str = ""
    cause: Exception | None = None


class MediaFailure(enum.StrEnum):
    """The structural reasons a media command can fail BeatCue."""

    EXIT_NON_ZERO = "exit_non_zero"
    COMMAND = "command"
    MALFORMED_JSON = "malformed_json"
    MALFORMED_STREAM = "malformed_stream"
    NON_OBJECT_DOCUMENT = "non_object_document"
    MISSING_DURATION = "missing_duration"
    NON_POSITIVE_DURATION = "non_positive_duration"
    NO_VIDEO_STREAM = "no_video_stream"
    MISSING_FRAME_RATE = "missing_frame_rate"
    MISSING_DIMENSIONS = "missing_dimensions"


_MESSAGES = {
    MediaFailure.EXIT_NON_ZERO: (
        "{program} exited with status {exit_code} for {source}{diagnostic}"
    ),
    MediaFailure.COMMAND: "{program} could not run: {reason}",
    MediaFailure.MALFORMED_JSON: "{program} produced malformed JSON for {source}",
    MediaFailure.MALFORMED_STREAM: (
        "{program} produced a stream without a usable index for {source}"
    ),
    MediaFailure.NON_OBJECT_DOCUMENT: (
        "{program} produced a non-object JSON document for {source}"
    ),
    MediaFailure.MISSING_DURATION: "{program} reported no usable duration for {source}",
    MediaFailure.NON_POSITIVE_DURATION: (
        "{program} reported a non-positive duration for {source}"
    ),
    MediaFailure.NO_VIDEO_STREAM: (
        "{program} reported no usable video stream for {source}"
    ),
    MediaFailure.MISSING_FRAME_RATE: (
        "{program} reported no usable frame rate for {source}"
    ),
    MediaFailure.MISSING_DIMENSIONS: (
        "{program} reported no usable dimensions for {source}"
    ),
}


def _bounded_stderr_tail(outcome: CommandOutcome | None) -> str:
    """Return at most the last 2,000 characters of captured standard error."""
    if outcome is None:
        return ""
    return (outcome.stderr or "")[-_MAX_STDERR_TAIL_CHARS:]


class MediaAdapterError(InputMediaError):
    """A media adapter could not complete its work.

    Attributes
    ----------
    failure:
        The structural failure kind.
    program:
        The tool that failed.
    outcome:
        The recorded command outcome, when the command ran and exited.
    source:
        The media path the adapter was working on, when it had one.
    reason:
        The concise failure reason, or the bounded standard-error diagnostic
        for a non-zero exit.
    """

    def __init__(self, failure: MediaFailure, detail: FailureDetail) -> None:
        """Build the message for ``failure`` and record its context.

        Parameters
        ----------
        failure:
            The structural failure kind.
        detail:
            The tool, media path, command outcome, short reason, and the
            exception to chain as ``__cause__``.
        """
        tail = (
            _bounded_stderr_tail(detail.outcome)
            if failure is MediaFailure.EXIT_NON_ZERO
            else ""
        )
        reason = detail.reason or tail or failure.value
        diagnostic = f": {tail}" if tail else ""
        message = _MESSAGES[failure].format(
            program=detail.program,
            source=detail.source,
            reason=reason,
            exit_code=(
                detail.outcome.exit_code if detail.outcome is not None else None
            ),
            diagnostic=diagnostic,
        )
        super().__init__(message)
        self.failure = failure
        self.program = detail.program
        self.source = detail.source
        self.outcome = detail.outcome
        self.reason = reason
        self.__cause__ = detail.cause


class MediaProbeError(MediaAdapterError):
    """`ffprobe` could not describe the input as usable media."""


class AudioExtractionError(MediaAdapterError):
    """`ffmpeg` could not extract audio from the input.

    Media with no audio stream is a diagnostic rather than a failure: the
    application layer checks ``ProbedMedia.has_audio`` before asking for
    extraction, so this error means the extraction genuinely failed.
    """
