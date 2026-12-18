"""CmdMox tests for the `ffprobe` media-probe adapter.

The shim returns fixed JSON documents, so these tests pin the argument vector,
the stdout-only parsing rule, and every failure the design names: a missing
binary, malformed JSON, a non-zero exit, and media whose streams BeatCue must
interpret. Real-process behaviour is covered in
``test_media_real_process.py``.
"""

from __future__ import annotations

import copy
import json
import pathlib
import typing as typ

import pytest
from hypothesis import given
from hypothesis import strategies as st

from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.adapters.outbound.media_ffprobe import (
    FfprobeMediaProbe,
    parse_ffprobe_document,
    parse_frame_rate,
)
from beatcue.domain.media import MediaMetadata, MediaStreamKind
from beatcue.domain.media_errors import MediaFailure, MediaProbeError

if typ.TYPE_CHECKING:
    from cmd_mox import CmdMox

    from beatcue.domain.ports import CommandRunner

FIXTURE = (
    pathlib.Path(__file__).parent / "fixtures" / "ffprobe" / "solid-colour-mpeg4.json"
)

pytest_plugins = ["cmd_mox.pytest_plugin"]

VALID_DOCUMENT = """
{
  "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264",
     "duration": "12.5", "width": 1920, "height": 1080},
    {"index": 1, "codec_type": "audio", "codec_name": "aac",
     "duration": "12.5", "sample_rate": "48000"}
  ],
  "format": {"duration": "12.5", "format_name": "mov,mp4,m4a"}
}
"""


def _probe(runner: CuprumCommandRunner | None = None) -> FfprobeMediaProbe:
    """Return a probe over the production command runner."""
    return FfprobeMediaProbe(runner or CuprumCommandRunner())


def test_probe_parses_json_from_stdout(cmd_mox: CmdMox, tmp_path: pathlib.Path) -> None:
    """The probe builds the documented vector and parses the JSON document."""
    source = tmp_path / "clip.mp4"
    cmd_mox.mock("ffprobe").with_args(
        "-v",
        "error",
        "-of",
        "json",
        "-show_entries",
        (
            "format=duration:stream=index,codec_type,width,height,"
            "avg_frame_rate,r_frame_rate,duration:"
            "stream_disposition=attached_pic"
        ),
        str(source.resolve()),
    ).returns(stdout=VALID_DOCUMENT)

    media = _probe().probe(source)

    assert media.duration_seconds == pytest.approx(12.5)
    assert media.format_name == "mov,mp4,m4a"
    assert media.has_audio
    assert media.video_stream is not None
    assert media.video_stream.width == 1920
    assert media.video_stream.height == 1080
    assert media.streams[1].kind is MediaStreamKind.AUDIO
    assert media.streams[1].stream_index == 1
    assert media.streams[1].sample_rate_hz == 48_000


def test_probe_ignores_stderr_text(cmd_mox: CmdMox, tmp_path: pathlib.Path) -> None:
    """Diagnostic stderr is never parsed as data."""
    source = tmp_path / "clip.mp4"
    cmd_mox.mock("ffprobe").returns(
        stdout=VALID_DOCUMENT,
        stderr="ffprobe version 7.1.5 ... [noise]",
    )

    media = _probe().probe(source)

    assert media.duration_seconds == pytest.approx(12.5)


def test_probe_reports_malformed_json(cmd_mox: CmdMox, tmp_path: pathlib.Path) -> None:
    """A malformed document raises a probe error carrying the outcome."""
    cmd_mox.mock("ffprobe").returns(stdout="{not json")

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "clip.mp4")

    assert excinfo.value.outcome is not None
    assert excinfo.value.outcome.exit_code == 0


def test_probe_reports_a_non_zero_exit(cmd_mox: CmdMox, tmp_path: pathlib.Path) -> None:
    """A non-zero exit raises a probe error carrying the outcome."""
    cmd_mox.mock("ffprobe").returns(stdout="", stderr="bad input", exit_code=1)

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "clip.mp4")

    assert excinfo.value.outcome is not None
    assert excinfo.value.outcome.exit_code == 1


def test_probe_reports_a_missing_duration(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A document without a usable duration is rejected, not guessed."""
    cmd_mox.mock("ffprobe").returns(stdout='{"streams": [], "format": {}}')

    with pytest.raises(MediaProbeError):
        _probe().probe(tmp_path / "clip.mp4")


def test_probe_reports_unrecognized_media(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Recognized-container failure surfaces the failed command result."""
    cmd_mox.mock("ffprobe").returns(
        stdout="", stderr="Invalid data found when processing input", exit_code=1
    )

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "garbage.mp4")

    assert excinfo.value.outcome is not None
    assert "Invalid data" in excinfo.value.outcome.stderr


def test_probe_marks_media_without_audio(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Media with no audio stream reports `has_audio` false rather than failing."""
    cmd_mox.mock("ffprobe").returns(
        stdout="""
        {
          "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "mpeg4",
             "width": 320, "height": 180}
          ],
          "format": {"duration": "2.0", "format_name": "mov"}
        }
        """
    )

    media = _probe().probe(tmp_path / "video-only.mp4")

    assert not media.has_audio
    assert media.video_stream is not None


def test_probe_rejects_a_non_object_document(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A JSON array is not a document BeatCue can interpret."""
    cmd_mox.mock("ffprobe").returns(stdout="[1, 2, 3]")

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "clip.mp4")

    assert excinfo.value.failure is MediaFailure.NON_OBJECT_DOCUMENT


def test_probe_rejects_a_non_positive_duration(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A zero or negative duration is rejected rather than accepted."""
    cmd_mox.mock("ffprobe").returns(
        stdout='{"streams": [], "format": {"duration": "0"}}'
    )

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "clip.mp4")

    assert excinfo.value.failure is MediaFailure.NON_POSITIVE_DURATION


def test_probe_wraps_a_command_failure(cmd_mox: CmdMox, tmp_path: pathlib.Path) -> None:
    """A runner failure that is not a non-zero exit becomes a probe error."""
    from beatcue.domain.command_errors import CommandSpawnError

    class _FailingRunner:
        """A runner whose text route always fails to start."""

        def run(self, request: object) -> object:
            """Raise the spawn failure under test."""
            program, reason = "ffprobe", "permission denied"
            raise CommandSpawnError(program, reason)

        def run_bytes(self, request: object) -> object:
            """Fail: the probe never uses byte mode."""
            msg = "bytes mode is not used by the probe"
            raise AssertionError(msg)

    with pytest.raises(MediaProbeError) as excinfo:
        FfprobeMediaProbe(typ.cast("CommandRunner", _FailingRunner())).probe(
            tmp_path / "clip.mp4"
        )

    assert excinfo.value.failure is MediaFailure.COMMAND


def test_probe_rejects_a_stream_without_a_usable_index(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A malformed stream entry raises a structured probe error."""
    cmd_mox.mock("ffprobe").returns(
        stdout="""
        {
          "streams": [{"index": "not-a-number", "codec_type": "video"}],
          "format": {"duration": "1.0"}
        }
        """
    )

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "clip.mp4")

    assert excinfo.value.failure is MediaFailure.MALFORMED_STREAM
    assert excinfo.value.outcome is not None


def test_probe_rejects_an_overflowing_stream_index(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A numeric index too large for int() is a structured probe error."""
    cmd_mox.mock("ffprobe").returns(
        stdout=(
            '{"streams": [{"index": 1e400, "codec_type": "video"}],'
            ' "format": {"duration": "1.0"}}'
        )
    )

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "clip.mp4")

    assert excinfo.value.failure is MediaFailure.MALFORMED_STREAM


def _fixture_document() -> dict[str, typ.Any]:
    """Load a fresh copy of the captured solid-colour document."""
    return typ.cast("dict[str, typ.Any]", json.loads(FIXTURE.read_text("utf-8")))


def test_fixture_document_maps_to_media_metadata() -> None:
    """The captured document yields the expected metadata fields."""
    probed = parse_ffprobe_document(
        json.dumps(_fixture_document()), pathlib.Path("clip.mp4")
    )

    media = MediaMetadata.from_probed(probed)

    assert media.duration_seconds == pytest.approx(1.0)
    assert media.fps == pytest.approx(4.0)
    assert (media.width, media.height) == (64, 48)
    assert not media.has_audio


def test_document_with_audio_marks_has_audio() -> None:
    """An audio stream makes has_audio true."""
    document = _fixture_document()
    document["streams"].append({
        "index": 1,
        "codec_type": "audio",
        "sample_rate": "48000",
    })

    probed = parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))

    assert MediaMetadata.from_probed(probed).has_audio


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
    "document",
    [
        {
            "streams": [{"index": 0, "codec_type": "audio"}],
            "format": {"duration": "1.0"},
        },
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
        {},
    ],
    ids=["audio-only", "cover-art-only", "empty-document"],
)
def test_documents_without_a_usable_video_stream_are_rejected(
    document: dict[str, typ.Any],
) -> None:
    """No usable video stream raises MediaProbeError."""
    with pytest.raises(MediaProbeError):
        parse_ffprobe_document(json.dumps(document), pathlib.Path("clip.mp4"))


@given(
    numerator=st.integers(min_value=1, max_value=100_000),
    denominator=st.integers(min_value=1, max_value=100_000),
)
def test_parse_frame_rate_matches_division(numerator: int, denominator: int) -> None:
    """A rational rate string parses to numerator divided by denominator."""
    rate = parse_frame_rate(f"{numerator}/{denominator}")

    assert rate == pytest.approx(numerator / denominator)


@pytest.mark.parametrize(
    "text", ["", "N/A", "4", "0/1", "-4/1", "4/0", "abc/def", "4/abc"]
)
def test_parse_frame_rate_rejects_invalid_values(text: str) -> None:
    """Malformed, zero, or negative rates raise ValueError."""
    with pytest.raises(ValueError, match="frame rate"):
        parse_frame_rate(text)
