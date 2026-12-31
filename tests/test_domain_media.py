"""Tests for domain media metadata, pixel buffers, and frame samples."""

from __future__ import annotations

import math
import pathlib
import typing as typ

import pytest

from beatcue.domain.errors import InvalidDomainValueError
from beatcue.domain.media import (
    FrameSample,
    MediaMetadata,
    MediaStreamKind,
    PixelBuffer,
    ProbedMedia,
    ProbedStream,
)


def test_valid_media_metadata_and_defaults() -> None:
    """Valid metadata constructs and keeps its fields."""
    media = MediaMetadata(
        source_path="clip.mp4",
        duration_seconds=1.0,
        fps=4.0,
        width=64,
        height=48,
        has_audio=False,
    )

    assert media.duration_seconds == pytest.approx(1.0)
    assert media.fps == pytest.approx(4.0)
    assert (media.width, media.height) == (64, 48)


def _metadata(**overrides: object) -> MediaMetadata:
    """Build metadata from valid defaults with field overrides."""
    fields: dict[str, object] = {
        "source_path": "clip.mp4",
        "duration_seconds": 1.0,
        "fps": 4.0,
        "width": 64,
        "height": 48,
        "has_audio": False,
    }
    fields.update(overrides)
    return MediaMetadata(**typ.cast("dict[str, typ.Any]", fields))


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"duration_seconds": 0.0}, "duration"),
        ({"duration_seconds": -1.0}, "duration"),
        ({"duration_seconds": math.nan}, "duration"),
        ({"duration_seconds": math.inf}, "duration"),
        ({"fps": 0.0}, "fps"),
        ({"fps": -4.0}, "fps"),
        ({"fps": math.nan}, "fps"),
        ({"fps": math.inf}, "fps"),
        ({"width": 0}, "dimensions"),
        ({"height": 0}, "dimensions"),
        ({"width": -1}, "dimensions"),
        ({"duration_seconds": True}, "duration"),
        ({"fps": "4"}, "fps"),
        ({"width": True}, "dimensions"),
        ({"width": 4.5}, "dimensions"),
    ],
)
def test_media_metadata_rejects_invalid_fields(
    overrides: dict[str, object], match: str
) -> None:
    """Duration, frame rate, and dimensions each enforce their invariants."""
    with pytest.raises(InvalidDomainValueError, match=match):
        _metadata(**overrides)


def test_pixel_buffer_accepts_exact_packed_rgb() -> None:
    """A packed RGB buffer with the exact length is accepted."""
    pixels = PixelBuffer(width=2, height=1, data=bytes(range(6)))

    assert len(pixels.data) == 6


@pytest.mark.parametrize(
    ("width", "height", "data"),
    [
        (0, 1, b""),
        (1, 0, b""),
        (-1, 1, b""),
        (1, 1, b"\x00\x00"),
        (1, 1, b"\x00\x00\x00\x00"),
        (1, 1, "not-bytes"),  # type: ignore[arg-type]
    ],
)
def test_pixel_buffer_rejects_invalid_shape_or_payload(
    width: int, height: int, data: bytes
) -> None:
    """Invalid dimensions or payload length are rejected."""
    with pytest.raises(InvalidDomainValueError):
        PixelBuffer(width=width, height=height, data=data)


def test_frame_sample_accepts_finite_non_negative_timestamp() -> None:
    """A valid frame sample stores its timestamp and pixels."""
    pixels = PixelBuffer(width=1, height=1, data=b"\x01\x02\x03")
    sample = FrameSample(timestamp_seconds=0.0, pixels=pixels)

    assert sample.timestamp_seconds == pytest.approx(0.0)
    assert sample.pixels is pixels


@pytest.mark.parametrize("timestamp", [-0.1, math.nan, math.inf])
def test_frame_sample_rejects_invalid_timestamp(timestamp: float) -> None:
    """Timestamps must be finite and non-negative."""
    pixels = PixelBuffer(width=1, height=1, data=b"\x01\x02\x03")
    with pytest.raises(InvalidDomainValueError):
        FrameSample(timestamp_seconds=timestamp, pixels=pixels)


def test_probed_media_skips_attached_cover_art() -> None:
    """Attached cover art is not selected as the primary video stream."""
    art = ProbedStream(
        0, MediaStreamKind.VIDEO, "png", 1.0, 64, 48, None, 1.0, attached_pic=True
    )
    video = ProbedStream(1, MediaStreamKind.VIDEO, "mpeg4", 1.0, 64, 48, None, 4.0)
    probed = ProbedMedia(pathlib.Path("clip.mp4"), 1.0, (art, video), "mov")

    assert probed.video_stream is video


def test_media_metadata_from_probed_uses_video_stream_fields() -> None:
    """Conversion takes duration, fps, dimensions, and audio presence."""
    video = ProbedStream(0, MediaStreamKind.VIDEO, "mpeg4", 1.0, 64, 48, None, 4.0)
    audio = ProbedStream(1, MediaStreamKind.AUDIO, "aac", 1.0, None, None, 48000)
    probed = ProbedMedia(pathlib.Path("clip.mp4"), 1.0, (video, audio), "mov")

    media = MediaMetadata.from_probed(probed)

    assert media.source_path == "clip.mp4"
    assert media.fps == pytest.approx(4.0)
    assert (media.width, media.height) == (64, 48)
    assert media.has_audio


@pytest.mark.parametrize(
    "streams",
    [
        (),
        (ProbedStream(0, MediaStreamKind.VIDEO, "mpeg4", 1.0, 64, 48, None),),
        (
            ProbedStream(
                0,
                MediaStreamKind.VIDEO,
                "mpeg4",
                1.0,
                64,
                48,
                None,
                4.0,
                attached_pic=True,
            ),
        ),
        (ProbedStream(0, MediaStreamKind.VIDEO, "mpeg4", 1.0, None, 48, None, 4.0),),
        (ProbedStream(0, MediaStreamKind.VIDEO, "mpeg4", 1.0, 64, None, None, 4.0),),
    ],
)
def test_media_metadata_from_probed_rejects_unusable_video(
    streams: tuple[ProbedStream, ...],
) -> None:
    """Missing video, frame rate, or usable stream is rejected."""
    probed = ProbedMedia(pathlib.Path("clip.mp4"), 1.0, streams, "mov")
    with pytest.raises(InvalidDomainValueError):
        MediaMetadata.from_probed(probed)
