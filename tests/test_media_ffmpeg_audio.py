"""CmdMox tests for the `ffmpeg` audio-extraction adapter.

The shim pins the exact argument vector for both delivery routes and the two
failure paths the design names: a missing binary and a non-zero exit. Real
extraction against real media is covered in ``test_media_real_process.py``,
which is deliberately independent of these mocks.
"""

from __future__ import annotations

import typing as typ

import pytest

from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.adapters.outbound.media_ffmpeg_audio import (
    TARGET_CHANNELS,
    TARGET_SAMPLE_RATE_HZ,
    AudioExtractionError,
    FfmpegAudioExtractor,
)
from beatcue.domain.command_errors import ExecutableNotFoundError

if typ.TYPE_CHECKING:
    import pathlib

    from cmd_mox import CmdMox

pytest_plugins = ["cmd_mox.pytest_plugin"]


def _extractor(runner: CuprumCommandRunner | None = None) -> FfmpegAudioExtractor:
    """Return an extractor over the production command runner."""
    return FfmpegAudioExtractor(runner or CuprumCommandRunner())


def test_extract_to_file_builds_the_documented_vector(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """File-backed extraction names the destination in ffmpeg's own argv."""
    source = tmp_path / "clip.mp4"
    destination = tmp_path / "audio.wav"
    cmd_mox.mock("ffmpeg").with_args(
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        str(TARGET_CHANNELS),
        "-ar",
        str(TARGET_SAMPLE_RATE_HZ),
        "-f",
        "wav",
        str(destination),
    ).returns(stdout="", exit_code=0)
    destination.write_bytes(b"RIFF")

    extraction = _extractor().extract_to_file(source, destination)

    assert extraction.path == destination
    assert extraction.payload is None
    assert extraction.sample_rate_hz == TARGET_SAMPLE_RATE_HZ
    assert extraction.channels == TARGET_CHANNELS


def test_extract_to_bytes_builds_the_documented_vector(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Piped extraction writes raw little-endian PCM to stdout."""
    source = tmp_path / "clip.mp4"
    cmd_mox.mock("ffmpeg").with_args(
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        str(TARGET_CHANNELS),
        "-ar",
        str(TARGET_SAMPLE_RATE_HZ),
        "-f",
        "s16le",
        "-",
    ).returns(stdout="pcm-payload", exit_code=0)

    extraction = _extractor().extract_to_bytes(source)

    assert extraction.path is None
    assert extraction.payload == b"pcm-payload"


def test_extract_reports_a_non_zero_exit(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A non-zero exit raises an extraction error carrying the outcome."""
    cmd_mox.mock("ffmpeg").returns(stderr="no audio stream", exit_code=1)

    with pytest.raises(AudioExtractionError) as excinfo:
        _extractor().extract_to_file(tmp_path / "clip.mp4", tmp_path / "a.wav")

    assert excinfo.value.outcome is not None
    assert excinfo.value.outcome.exit_code == 1


def test_extract_reports_a_missing_binary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A catalogued but missing binary raises the dependency error."""
    empty_path = tmp_path / "empty-bin"
    empty_path.mkdir()
    monkeypatch.setenv("PATH", str(empty_path))

    with pytest.raises(AudioExtractionError) as excinfo:
        _extractor().extract_to_file(tmp_path / "clip.mp4", tmp_path / "a.wav")

    assert isinstance(excinfo.value.__cause__, ExecutableNotFoundError)
