"""Domain-owned error families for BeatCue value and I/O boundaries.

The families let callers route failures by meaning rather than by parsing
messages: a missing optional capability, invalid media input, or an output
refusal each has a stable base class.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import pathlib

    from beatcue.domain.ports import CommandOutcome


__all__ = [
    "BeatCueError",
    "DependencyUnavailableError",
    "EmptyFrameStreamError",
    "FrameSamplingError",
    "InputMediaError",
    "InvalidDomainValueError",
    "OutputError",
    "OutputExistsError",
]


class BeatCueError(Exception):
    """Base class for every structured BeatCue failure."""


class InvalidDomainValueError(BeatCueError, ValueError):
    """A domain value failed one of its construction invariants."""


class DependencyUnavailableError(BeatCueError):
    """An optional runtime capability required for the operation is absent."""


class InputMediaError(BeatCueError):
    """Reading or interpreting an input media file failed."""


class FrameSamplingError(InputMediaError):
    """A frame could not be sampled from a media source."""

    def __init__(
        self,
        source: pathlib.Path | None,
        reason: str,
        *,
        outcome: CommandOutcome | None = None,
    ) -> None:
        """Record the source, failure reason, and any failing command outcome.

        Parameters
        ----------
        source:
            The media path whose frame sampling failed, when known.
        reason:
            A concise description of the failed step.
        outcome:
            The recorded command outcome when an external command ran.
        """
        where = f" for {source}" if source is not None else ""
        super().__init__(f"frame sampling failed{where}: {reason}")
        self.source = source
        self.reason = reason
        self.outcome = outcome


class EmptyFrameStreamError(InputMediaError):
    """A frame sampler produced no frames for the requested source."""

    def __init__(self, source: pathlib.Path | None = None) -> None:
        """Record the media path that yielded no frames, when known.

        Parameters
        ----------
        source:
            The media path that produced an empty frame stream, when known.
        """
        where = f" from {source}" if source is not None else ""
        super().__init__(f"no frames were sampled{where}")
        self.source = source


class OutputError(BeatCueError):
    """Writing a cue output failed."""


class OutputExistsError(OutputError):
    """The target output path already exists and overwriting was refused."""

    def __init__(self, path: pathlib.Path) -> None:
        """Record the existing output path.

        Parameters
        ----------
        path:
            The output path the writer refused to replace.
        """
        super().__init__(f"output path already exists: {path}")
        self.path = path


def __getattr__(name: str) -> object:
    """Resolve media probe errors to their canonical definition."""
    if name == "MediaProbeError":
        from beatcue.domain.media_errors import MediaProbeError

        return MediaProbeError
    msg = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(msg)
