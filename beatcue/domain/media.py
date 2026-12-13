"""Domain values describing probed media.

These values are what a `MediaProbe` returns and what the application layer
consumes. They carry no Cuprum, NumPy, or OpenCV types, so an adapter may
change how it obtains them without touching a caller.
"""

from __future__ import annotations

import enum
import typing as typ

if typ.TYPE_CHECKING:
    import pathlib


class MediaStreamKind(enum.StrEnum):
    """The stream kinds BeatCue distinguishes when probing media."""

    VIDEO = "video"
    AUDIO = "audio"
    OTHER = "other"


class ProbedStream(typ.NamedTuple):
    """One elementary stream reported by `ffprobe`.

    The field is ``stream_index`` rather than ``index`` because a tuple already
    has an ``index`` method, and a NamedTuple field of that name would shadow it.
    """

    stream_index: int
    kind: MediaStreamKind
    codec_name: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    sample_rate_hz: int | None


class ProbedMedia(typ.NamedTuple):
    """The media facts BeatCue needs from one `ffprobe -of json` run."""

    source_path: pathlib.Path
    duration_seconds: float
    streams: tuple[ProbedStream, ...]
    format_name: str

    @property
    def has_audio(self) -> bool:
        """Whether any probed stream carries audio.

        Examples
        --------
        >>> audio = ProbedStream(
        ...     1, MediaStreamKind.AUDIO, "aac", 1.0, None, None, 48000
        ... )
        >>> ProbedMedia(Path("a.mp4"), 1.0, (audio,), "mov").has_audio
        True
        """
        return any(stream.kind is MediaStreamKind.AUDIO for stream in self.streams)

    @property
    def video_stream(self) -> ProbedStream | None:
        """The first video stream, if the media has one."""
        return next(
            (stream for stream in self.streams if stream.kind is MediaStreamKind.VIDEO),
            None,
        )
