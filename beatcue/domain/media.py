"""Domain values describing media, frames, and sampled pixels.

These values are what `MediaProbe` and `FrameSampler` return and what the
application layer consumes. They carry no Cuprum, NumPy, or OpenCV types, so an
adapter may change how it obtains them without touching a caller.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import math
import typing as typ

from beatcue.domain.errors import InvalidDomainValueError

if typ.TYPE_CHECKING:
    import pathlib


__all__ = [
    "FrameSample",
    "MediaMetadata",
    "MediaStreamKind",
    "PixelBuffer",
    "ProbedMedia",
    "ProbedStream",
]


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
    fps: float | None = None
    attached_pic: bool = False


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
        """The first usable video stream, ignoring attached cover art."""
        return next(
            (
                stream
                for stream in self.streams
                if stream.kind is MediaStreamKind.VIDEO and stream.attached_pic is False
            ),
            None,
        )


def _require_valid(*, condition: bool, message: str) -> None:
    """Raise InvalidDomainValueError when a validation condition fails."""
    if not condition:
        raise InvalidDomainValueError(message)


def _is_finite_positive(value: object) -> bool:
    """Return whether a value is a finite, strictly positive real number."""
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return all((math.isfinite(float(value)), float(value) > 0.0))


def _is_positive_int(value: object) -> bool:
    """Return whether a value is a positive integer, excluding booleans."""
    if isinstance(value, bool):
        return False
    if not isinstance(value, int):
        return False
    return value > 0


def _usable_video_stream(probed: ProbedMedia) -> ProbedStream:
    """Return the usable video stream or raise a domain error."""
    stream = probed.video_stream
    if stream is None:
        msg = "probed media has no usable video stream"
        raise InvalidDomainValueError(msg)
    return stream


def _video_fps(stream: ProbedStream) -> float:
    """Return the video stream frame rate or raise a domain error."""
    if stream.fps is None:
        msg = "probed video stream has no usable frame rate"
        raise InvalidDomainValueError(msg)
    return stream.fps


def _video_dimensions(stream: ProbedStream) -> tuple[int, int]:
    """Return the video stream dimensions or raise a domain error."""
    if stream.width is None or stream.height is None:
        msg = "probed video stream has no usable dimensions"
        raise InvalidDomainValueError(msg)
    return stream.width, stream.height


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class MediaMetadata:
    """The metadata needed to place cues on a media timeline."""

    source_path: str
    duration_seconds: float
    fps: float
    width: int
    height: int
    has_audio: bool

    def __post_init__(self) -> None:
        """Validate finite positive timing and positive integer dimensions.

        Raises
        ------
        InvalidDomainValueError
            If duration, frame rate, or dimensions violate the invariant.
        """
        _require_valid(
            condition=_is_finite_positive(self.duration_seconds),
            message="media duration must be finite and positive",
        )
        _require_valid(
            condition=_is_finite_positive(self.fps),
            message="media fps must be finite and positive",
        )
        _require_valid(
            condition=_is_positive_int(self.width),
            message="media dimensions must be positive integers",
        )
        _require_valid(
            condition=_is_positive_int(self.height),
            message="media dimensions must be positive integers",
        )

    @classmethod
    def from_probed(cls, probed: ProbedMedia) -> MediaMetadata:
        """Build validated metadata from one probed media document.

        Parameters
        ----------
        probed:
            The probe result whose first usable video stream supplies frame rate
            and dimensions.

        Raises
        ------
        InvalidDomainValueError
            If the media has no usable video stream, frame rate, or dimensions.

        Examples
        --------
        >>> stream = ProbedStream(
        ...     0, MediaStreamKind.VIDEO, "mpeg4", 1.0, 64, 48, None, 4.0
        ... )
        >>> media = ProbedMedia(Path("a.mp4"), 1.0, (stream,), "mov")
        >>> MediaMetadata.from_probed(media).fps
        4.0
        """
        stream = _usable_video_stream(probed)
        fps = _video_fps(stream)
        width, height = _video_dimensions(stream)
        return cls(
            source_path=str(probed.source_path),
            duration_seconds=probed.duration_seconds,
            fps=fps,
            width=width,
            height=height,
            has_audio=probed.has_audio,
        )


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class PixelBuffer:
    """A packed 8-bit RGB buffer, row-major, top row first."""

    width: int
    height: int
    data: bytes

    def __post_init__(self) -> None:
        """Validate positive dimensions and an exact RGB payload length.

        Raises
        ------
        InvalidDomainValueError
            If dimensions are not positive or the byte length does not match.
        """
        _require_valid(
            condition=_is_positive_int(self.width),
            message="pixel buffer dimensions must be positive integers",
        )
        _require_valid(
            condition=_is_positive_int(self.height),
            message="pixel buffer dimensions must be positive integers",
        )
        expected = self.width * self.height * 3
        message = f"pixel buffer data must be {expected} bytes of packed RGB"
        _require_valid(condition=isinstance(self.data, bytes), message=message)
        _require_valid(condition=len(self.data) == expected, message=message)


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class FrameSample:
    """One decoded frame and the presentation timestamp it represents."""

    timestamp_seconds: float
    pixels: PixelBuffer

    def __post_init__(self) -> None:
        """Reject a non-finite timestamp.

        Raises
        ------
        InvalidDomainValueError
            If the timestamp is not finite or negative.
        """
        _require_valid(
            condition=math.isfinite(self.timestamp_seconds),
            message="frame timestamp must be finite and non-negative",
        )
        _require_valid(
            condition=self.timestamp_seconds >= 0,
            message="frame timestamp must be finite and non-negative",
        )
