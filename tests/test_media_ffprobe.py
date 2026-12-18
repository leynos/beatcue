"""CmdMox tests for the `ffprobe` media-probe adapter.

The shim returns fixed JSON documents, so these tests pin the argument vector,
the stdout-only parsing rule, and every failure the design names: a missing
binary, malformed JSON, a non-zero exit, and media whose streams BeatCue must
interpret. Real-process behaviour is covered in
``test_media_real_process.py``.
"""

from __future__ import annotations

import json
import typing as typ

import pytest

from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.adapters.outbound.media_ffprobe import FfprobeMediaProbe
from beatcue.domain.media import MediaStreamKind
from beatcue.domain.media_errors import MediaFailure, MediaProbeError

if typ.TYPE_CHECKING:
    import pathlib

    from cmd_mox import CmdMox

    from beatcue.domain.ports import CommandRunner

FIXTURE = (
    pathlib.Path(__file__).parent / "fixtures" / "ffprobe" / "solid-colour-mpeg4.json"
)

VALID_DOCUMENT = """
{
  "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264",
     "duration": "12.5", "width": 1920, "height": 1080,
     "avg_frame_rate": "30000/1001"},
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
            "format=duration,format_name:stream=index,codec_type,"
            "codec_name,width,height,sample_rate,avg_frame_rate,"
            "r_frame_rate,duration:stream_disposition=attached_pic"
        ),
        str(source.resolve()),
    ).returns(stdout=VALID_DOCUMENT)

    media = _probe().probe(source)

    assert media.duration_seconds == pytest.approx(12.5)
    assert media.format_name == "mov,mp4,m4a"
    assert media.has_audio
    assert media.video_stream is not None
    assert media.video_stream.codec_name == "h264"
    assert media.video_stream.width == 1920
    assert media.video_stream.height == 1080
    assert media.video_stream.fps == pytest.approx(29.970, abs=0.001)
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
    """A non-zero exit carries the outcome, source, reason, and diagnostic."""
    source = tmp_path / "clip.mp4"
    cmd_mox.mock("ffprobe").returns(stdout="", stderr="bad input", exit_code=1)

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(source)

    error = excinfo.value
    assert error.outcome is not None
    assert error.outcome.exit_code == 1
    assert error.source == source
    assert error.reason == "bad input"
    assert str(error).endswith(": bad input")


def test_probe_bounds_the_non_zero_stderr_diagnostic(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Only the last 2,000 stderr characters enter the error message."""
    source = tmp_path / "clip.mp4"
    stderr = "DROP-MARKER-" + "x" * 2_500 + "-TAIL"
    tail = stderr[-2_000:]
    cmd_mox.mock("ffprobe").returns(stdout="", stderr=stderr, exit_code=2)

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(source)

    error = excinfo.value
    assert error.source == source
    assert error.reason == tail
    assert "DROP-MARKER-" not in str(error)
    assert str(error).endswith(tail)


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
             "width": 320, "height": 180, "avg_frame_rate": "25/1"}
          ],
          "format": {"duration": "2.0", "format_name": "mov"}
        }
        """
    )

    media = _probe().probe(tmp_path / "video-only.mp4")

    assert not media.has_audio
    assert media.video_stream is not None


@pytest.mark.parametrize(
    ("stream", "failure"),
    [
        (
            {"index": 0, "codec_type": "video", "width": 64, "height": 48},
            MediaFailure.MISSING_FRAME_RATE,
        ),
        (
            {"index": 0, "codec_type": "video", "avg_frame_rate": "4/1"},
            MediaFailure.MISSING_DIMENSIONS,
        ),
        (
            {
                "index": 0,
                "codec_type": "video",
                "width": 0,
                "height": 48,
                "avg_frame_rate": "4/1",
            },
            MediaFailure.MISSING_DIMENSIONS,
        ),
    ],
    ids=["missing-fps", "missing-dimensions", "zero-width"],
)
def test_probe_rejects_unusable_video_metadata(
    cmd_mox: CmdMox,
    tmp_path: pathlib.Path,
    stream: dict[str, object],
    failure: MediaFailure,
) -> None:
    """Unusable video metadata fails at the probe boundary with context."""
    source = tmp_path / "clip.mp4"
    cmd_mox.mock("ffprobe").returns(
        stdout=json.dumps({
            "streams": [stream],
            "format": {"duration": "1.0", "format_name": "mov"},
        })
    )

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(source)

    assert excinfo.value.failure is failure
    assert excinfo.value.source == source
    assert excinfo.value.outcome is not None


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


def test_probe_wraps_a_command_failure(tmp_path: pathlib.Path) -> None:
    """A runner failure that is not a non-zero exit becomes a probe error."""
    from beatcue.domain.command_errors import CommandSpawnError

    source = tmp_path / "clip.mp4"

    class _FailingRunner:
        """A runner whose text route always fails to start."""

        def run(self, _request: object) -> object:
            """Raise the spawn failure under test."""
            program, reason = "ffprobe", "permission denied"
            raise CommandSpawnError(program, reason)

        def run_bytes(self, _request: object) -> object:
            """Fail: the probe never uses byte mode."""
            msg = "bytes mode is not used by the probe"
            raise AssertionError(msg)

    with pytest.raises(MediaProbeError) as excinfo:
        FfprobeMediaProbe(typ.cast("CommandRunner", _FailingRunner())).probe(source)

    error = excinfo.value
    assert error.failure is MediaFailure.COMMAND
    assert error.source == source
    assert error.outcome is None
    assert error.reason == "could not start 'ffprobe': permission denied"
    assert "permission denied" in str(error)


@pytest.mark.parametrize(
    "document",
    [
        {
            "streams": [{"index": "not-a-number", "codec_type": "video"}],
            "format": {"duration": "1.0"},
        },
        {
            "streams": [{"index": 1e400, "codec_type": "video"}],
            "format": {"duration": "1.0"},
        },
    ],
    ids=["non-numeric-index", "overflowing-index"],
)
def test_probe_rejects_a_malformed_stream_index(
    cmd_mox: CmdMox,
    tmp_path: pathlib.Path,
    document: dict[str, object],
) -> None:
    """A malformed stream index raises a structured probe error."""
    cmd_mox.mock("ffprobe").returns(stdout=json.dumps(document))

    with pytest.raises(MediaProbeError) as excinfo:
        _probe().probe(tmp_path / "clip.mp4")

    assert excinfo.value.failure is MediaFailure.MALFORMED_STREAM
    assert excinfo.value.outcome is not None
