"""`ffmpeg`-backed implementation of the domain ``FrameSampler`` port.

Each sample is one lazy ``ffmpeg`` invocation that seeks to ``t = i /
sample_fps`` and writes a single binary PPM frame into a private temporary
directory. The directory is removed before the frame is yielded, so an
abandoned generator holds no files or directories between yields.
"""

from __future__ import annotations

import dataclasses as dc
import math
import pathlib
import re
import tempfile
import typing as typ

from beatcue.domain.command_errors import CommandError, CommandUnavailableError
from beatcue.domain.errors import FrameSamplingError, InvalidDomainValueError
from beatcue.domain.media import FrameSample, PixelBuffer
from beatcue.domain.ports import CommandOutcome, CommandRequest, CommandRunner

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROGRAM = "ffmpeg"
REQUIRED_PROGRAMS: frozenset[str] = frozenset({PROGRAM})
DEFAULT_SAMPLE_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_SAMPLES = 2_400

_WHITESPACE = b" \t\r\n\v\f"
_MAX_PPM_VALUE = 255
_IGNORABLE_HEADER = re.compile(rb"(?:[ \t\r\n\v\f]+|#[^\n]*(?:\n|$))*")
_HEADER_TOKEN = re.compile(rb"[^ \t\r\n\v\f#]+")


__all__ = [
    "DEFAULT_MAX_SAMPLES",
    "DEFAULT_SAMPLE_TIMEOUT_SECONDS",
    "PROGRAM",
    "REQUIRED_PROGRAMS",
    "FfmpegFrameSampler",
    "parse_ppm",
]


class FfmpegFrameSampler:
    """Sample single frames through `ffmpeg` via the command runner port."""

    def __init__(
        self,
        runner: CommandRunner,
        *,
        timeout_seconds: float = DEFAULT_SAMPLE_TIMEOUT_SECONDS,
        max_samples: int = DEFAULT_MAX_SAMPLES,
    ) -> None:
        """Create a sampler over a command runner.

        Parameters
        ----------
        runner:
            The shared command runner every invocation goes through.
        timeout_seconds:
            Explicit deadline for each single-frame invocation.
        max_samples:
            Hard cap on frames produced before the sampler fails.
        """
        self._runner = runner
        self._timeout = timeout_seconds
        self._max_samples = max_samples

    def sample(
        self, source: pathlib.Path, *, sample_fps: float
    ) -> cabc.Iterator[FrameSample]:
        """Yield frames at ``sample_fps`` until end of stream or the cap.

        Parameters
        ----------
        source:
            The local media path to sample.
        sample_fps:
            Sampling rate in frames per second; must be finite and positive.

        Yields
        ------
        FrameSample
            One frame with its requested timestamp and packed RGB pixels.

        Raises
        ------
        InvalidDomainValueError
            If ``sample_fps`` is not finite and positive.
        FrameSamplingError
            If `ffmpeg` fails, returns a malformed PPM, or exceeds the cap.
        """
        if not math.isfinite(sample_fps) or sample_fps <= 0:
            msg = "sample_fps must be finite and positive"
            raise InvalidDomainValueError(msg)
        return self._iter_samples(source, sample_fps)

    def _iter_samples(
        self, source: pathlib.Path, sample_fps: float
    ) -> cabc.Iterator[FrameSample]:
        """Yield frames lazily, one invocation per frame until end of stream."""
        resolved = source.resolve()
        index = 0
        while True:
            timestamp = index / sample_fps
            pixels = self._sample_once(source, resolved, timestamp)
            if pixels is None:
                return
            if index >= self._max_samples:
                # Probe one frame past the cap so a stream of exactly
                # max_samples frames ends cleanly via the end-of-stream rule,
                # while a stream with another frame reports the cap error.
                msg = f"sample cap of {self._max_samples} frames exceeded"
                raise FrameSamplingError(source, msg)
            yield FrameSample(timestamp_seconds=timestamp, pixels=pixels)
            index += 1

    def _sample_once(
        self,
        source: pathlib.Path,
        resolved: pathlib.Path,
        timestamp: float,
    ) -> PixelBuffer | None:
        """Sample one frame, returning ``None`` at end of stream."""
        with tempfile.TemporaryDirectory(prefix="beatcue-frame-") as directory:
            frame_path = pathlib.Path(directory) / "frame.ppm"
            request = CommandRequest(
                program=PROGRAM,
                argv=(
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    # Disable FFmpeg's default autorotation so a display matrix
                    # cannot swap the decoded frame's width and height away
                    # from the coded dimensions the probe reports for this
                    # stream.
                    "-noautorotate",
                    "-ss",
                    f"{timestamp:.6f}",
                    "-i",
                    str(resolved),
                    # Match ProbedMedia.video_stream: the first non-attached
                    # video stream. FFmpeg's default picks the highest
                    # resolution stream instead, which can differ.
                    "-map",
                    "0:V:0",
                    "-frames:v",
                    "1",
                    "-an",
                    "-f",
                    "image2",
                    "-c:v",
                    "ppm",
                    "-pix_fmt",
                    "rgb24",
                    "-update",
                    "1",
                    "-n",
                    str(frame_path),
                ),
                timeout_seconds=self._timeout,
            )
            outcome = self._run(source, request)
            if not outcome.succeeded:
                msg = f"ffmpeg exited with status {outcome.exit_code}"
                raise FrameSamplingError(source, msg, outcome=outcome)
            if not frame_path.exists():
                return None
            data = frame_path.read_bytes()
        return _parse_ppm(data, source)

    def _run(self, source: pathlib.Path, request: CommandRequest) -> CommandOutcome:
        """Run one request, translating command failures into sampler errors."""
        try:
            return self._runner.run(request)
        except CommandUnavailableError:
            raise
        except CommandError as exc:
            raise FrameSamplingError(source, str(exc)) from exc


def parse_ppm(data: bytes) -> PixelBuffer:
    r"""Parse one binary P6 PPM image with maximum value 255.

    Parameters
    ----------
    data:
        The complete PPM file payload.

    Returns
    -------
    PixelBuffer
        The validated packed RGB pixel buffer.

    Raises
    ------
    FrameSamplingError
        If the magic, dimensions, maximum value, header whitespace, or payload
        length is invalid.

    Examples
    --------
    >>> parse_ppm(b"P6\n1 1\n255\n" + bytes([1, 2, 3])).data
    b'\x01\x02\x03'
    """
    return _parse_ppm(data, None)


def _parse_ppm(data: bytes, source: pathlib.Path | None) -> PixelBuffer:
    """Parse a P6 PPM payload with an explicit source for error context."""
    header, separator = _parse_header(data, source)
    width, height = header.width, header.height
    expected = width * height * 3
    raster_start = _raster_start(data, separator, expected)
    payload = data[raster_start:]
    if len(payload) != expected:
        _fail(
            source,
            f"PPM payload is {len(payload)} bytes, expected {expected}",
        )
    return PixelBuffer(width=width, height=height, data=payload)


def _raster_start(data: bytes, separator: int, expected: int) -> int:
    """Return the raster offset after the header's one-byte separator.

    The P6 grammar consumes exactly one whitespace byte after ``maxval``. Some
    producers instead emit a two-byte CRLF line ending, so when the strict
    one-byte offset cannot match the expected payload length and the separator
    is CRLF, accept the second byte as padding. The strict case wins whenever
    its length matches, preserving a valid raster whose first pixel byte is LF.
    """
    strict = separator + 1
    if len(data) - strict == expected:
        return strict
    is_crlf = data[separator : separator + 2] == b"\r\n"
    if is_crlf and len(data) - strict - 1 == expected:
        return strict + 1
    return strict


@dc.dataclass(frozen=True, slots=True)
class _PpmHeader:
    """The validated dimensions of one P6 PPM header."""

    width: int
    height: int


def _parse_header(data: bytes, source: pathlib.Path | None) -> tuple[_PpmHeader, int]:
    """Parse a P6 PPM header and return its dimensions and separator offset."""
    magic, position = _read_token(data, 0, source)
    if magic != b"P6":
        _fail(source, f"unsupported PPM magic {magic!r}")
    width_token, position = _read_token(data, position, source)
    width = _parse_positive_int(width_token, "width", source)
    height_token, position = _read_token(data, position, source)
    height = _parse_positive_int(height_token, "height", source)
    maxval_token, position = _read_token(data, position, source)
    maxval = _parse_int(maxval_token, "maximum value", source)
    if maxval != _MAX_PPM_VALUE:
        _fail(
            source,
            f"PPM maximum value must be {_MAX_PPM_VALUE}, got {maxval}",
        )
    if position >= len(data) or data[position] not in _WHITESPACE:
        _fail(source, "PPM header is missing whitespace before raster")
    return _PpmHeader(width=width, height=height), position


def _read_token(
    data: bytes, position: int, source: pathlib.Path | None
) -> tuple[bytes, int]:
    """Read the next non-comment header token and return its end position."""
    match = _IGNORABLE_HEADER.match(data, position)
    start = match.end() if match is not None else position
    token = _HEADER_TOKEN.match(data, start)
    if token is None:
        _fail(source, "PPM header ended before a required token")
    return token.group(0), token.end()


def _parse_positive_int(token: bytes, label: str, source: pathlib.Path | None) -> int:
    """Parse one positive integer token, rejecting non-digits and zero."""
    value = _parse_int(token, label, source)
    if value <= 0:
        _fail(source, f"PPM {label} must be positive, got {value}")
    return value


def _parse_int(token: bytes, label: str, source: pathlib.Path | None) -> int:
    """Parse one integer header token."""
    if not token.isdigit():
        _fail(source, f"PPM {label} is not numeric: {token!r}")
    try:
        return int(token)
    except ValueError:
        _fail(source, f"PPM {label} is too large: {token[:16]!r}")


def _fail(source: pathlib.Path | None, reason: str) -> typ.NoReturn:
    """Raise a frame-sampling error for a malformed PPM payload."""
    raise FrameSamplingError(source, reason)
