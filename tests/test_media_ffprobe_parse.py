"""Pure-parser tests for `ffprobe` JSON documents.

The adapter tests in ``test_media_ffprobe.py`` cover the command boundary and
outcome propagation. These tests map captured documents through the pure
parsing helpers without starting a process.
"""

from __future__ import annotations

import copy
import json
import pathlib
import typing as typ

import pytest
from hypothesis import given
from hypothesis import strategies as st

from beatcue.adapters.outbound.media_ffprobe import (
    parse_ffprobe_document,
    parse_frame_rate,
)
from beatcue.domain.media import MediaMetadata
from beatcue.domain.media_errors import MediaFailure, MediaProbeError

FIXTURE = (
    pathlib.Path(__file__).parent / "fixtures" / "ffprobe" / "solid-colour-mpeg4.json"
)


def _fixture_document() -> dict[str, typ.Any]:
    """Load a fresh copy of the captured solid-colour document."""
    return typ.cast("dict[str, typ.Any]", json.loads(FIXTURE.read_text("utf-8")))


def test_fixture_document_maps_to_media_metadata() -> None:
    """The captured document yields every preserved metadata field."""
    probed = parse_ffprobe_document(
        json.dumps(_fixture_document()), pathlib.Path("clip.mp4")
    )

    media = MediaMetadata.from_probed(probed)

    assert media.duration_seconds == pytest.approx(1.0)
    assert media.fps == pytest.approx(4.0)
    assert (media.width, media.height) == (64, 48)
    assert not media.has_audio
    assert probed.format_name == "mov,mp4,m4a,3gp,3g2,mj2"
    assert probed.video_stream is not None
    assert probed.video_stream.codec_name == "mpeg4"


def test_document_with_audio_preserves_sample_rate() -> None:
    """An audio stream makes has_audio true and keeps its sample rate."""
    document = _fixture_document()
    document["streams"].append({
        "index": 1,
        "codec_type": "audio",
        "codec_name": "aac",
        "sample_rate": "48000",
    })

    probed = parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert MediaMetadata.from_probed(probed).has_audio
    assert probed.streams[1].codec_name == "aac"
    assert probed.streams[1].sample_rate_hz == 48_000


def test_avg_frame_rate_falls_back_to_r_frame_rate() -> None:
    """A 0/0 average rate falls back to the raw stream rate."""
    document = _fixture_document()
    stream = document["streams"][0]
    stream["avg_frame_rate"] = "0/0"
    stream["r_frame_rate"] = "25/1"

    probed = parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert MediaMetadata.from_probed(probed).fps == pytest.approx(25.0)


def test_format_duration_falls_back_to_video_stream_duration() -> None:
    """A missing or N/A container duration uses the video stream duration."""
    document = _fixture_document()
    document["format"]["duration"] = "N/A"
    document["streams"][0]["duration"] = "2.5"

    probed = parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert probed.duration_seconds == pytest.approx(2.5)


def test_invalid_video_stream_duration_falls_through_to_probe_error() -> None:
    """An unusable fallback duration still becomes a structured probe error."""
    document = _fixture_document()
    document["format"]["duration"] = "N/A"
    document["streams"][0]["duration"] = "0"

    with pytest.raises(MediaProbeError) as excinfo:
        parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert excinfo.value.failure is MediaFailure.MISSING_DURATION


def test_attached_pic_accepts_an_unparseable_disposition_as_absent() -> None:
    """A malformed attached_pic flag describes no cover art."""
    document = _fixture_document()
    document["streams"][0]["disposition"] = {"attached_pic": "not-a-number"}

    probed = parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert probed.video_stream is not None
    assert not probed.video_stream.attached_pic


def test_attached_cover_art_is_ignored_when_selecting_video() -> None:
    """The first non-attached video stream supplies metadata."""
    document = _fixture_document()
    cover = {
        "index": 0,
        "codec_type": "video",
        "codec_name": "png",
        "width": 10,
        "height": 10,
        "avg_frame_rate": "1/1",
        "disposition": {"attached_pic": 1},
    }
    video = copy.deepcopy(document["streams"][0])
    video["index"] = 1
    document["streams"] = [cover, video]

    probed = parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert probed.video_stream is not None
    assert probed.video_stream.stream_index == 1
    assert probed.streams[0].attached_pic
    media = MediaMetadata.from_probed(probed)
    assert (media.width, media.height) == (64, 48)
    assert media.fps == pytest.approx(4.0)


@pytest.mark.parametrize(
    ("document", "failure"),
    [
        (
            {
                "streams": [{"index": 0, "codec_type": "audio"}],
                "format": {"duration": "1.0"},
            },
            MediaFailure.NO_VIDEO_STREAM,
        ),
        (
            {
                "streams": [
                    {
                        "index": 0,
                        "codec_type": "video",
                        "disposition": {"attached_pic": 1},
                    },
                    {"index": 1, "codec_type": "audio"},
                ],
                "format": {"duration": "1.0"},
            },
            MediaFailure.NO_VIDEO_STREAM,
        ),
        ({}, MediaFailure.MISSING_DURATION),
    ],
    ids=["audio-only", "cover-art-only", "empty-document"],
)
def test_documents_without_a_usable_video_stream_are_rejected(
    document: dict[str, typ.Any],
    failure: MediaFailure,
) -> None:
    """Unusable or missing media structure raises the documented probe error."""
    with pytest.raises(MediaProbeError) as excinfo:
        parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert excinfo.value.failure is failure


@given(
    numerator=st.integers(min_value=1, max_value=100_000),
    denominator=st.integers(min_value=1, max_value=100_000),
)
def test_parse_frame_rate_matches_division(numerator: int, denominator: int) -> None:
    """A rational rate string parses to numerator divided by denominator."""
    rate = parse_frame_rate(f"{numerator}/{denominator}")

    assert rate == pytest.approx(numerator / denominator)


@pytest.mark.parametrize(
    "text",
    ["", "N/A", "4", "0/1", "-4/1", "1/-4", "4/0", "abc/def", "4/abc"],
)
def test_parse_frame_rate_rejects_invalid_values(text: str) -> None:
    """Malformed, zero, or negative rates raise ValueError."""
    with pytest.raises(ValueError, match="frame rate"):
        parse_frame_rate(text)
