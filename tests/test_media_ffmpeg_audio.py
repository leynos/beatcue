"""CmdMox tests for the `ffmpeg` audio-extraction adapter.

The shim pins the exact argument vector for both delivery routes and the two
failure paths the design names: a missing binary and a non-zero exit. Real
extraction against real media is covered in ``test_media_real_process.py``,
which is deliberately independent of these mocks.
"""

from __future__ import annotations

import pathlib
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
from beatcue.domain.media_errors import MediaFailure

if typ.TYPE_CHECKING:
    from cmd_mox import CmdMox
    from cmd_mox.ipc import Invocation

    from beatcue.domain.ports import CommandRunner

pytest_plugins = ["cmd_mox.pytest_plugin"]


def _extractor(runner: CuprumCommandRunner | None = None) -> FfmpegAudioExtractor:
    """Return an extractor over the production command runner."""
    return FfmpegAudioExtractor(runner or CuprumCommandRunner())


def test_extract_to_file_writes_atomically_to_a_temporary_path(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """File-backed extraction writes a temporary file, then renames it."""
    source = tmp_path / "clip.mp4"
    destination = tmp_path / "audio.wav"
    captured: dict[str, str] = {}

    def _write_temporary(invocation: Invocation) -> tuple[str, str, int]:
        """Write the temporary output file the adapter then renames."""
        temporary = invocation.args[-1]
        captured["temporary"] = temporary
        assert pathlib.Path(temporary).parent == tmp_path
        pathlib.Path(temporary).write_bytes(b"RIFF")
        return ("", "", 0)

    cmd_mox.mock("ffmpeg").with_matching_args(
        *([lambda a: a == "-nostdin"]),
        *([lambda a: a == "-v"]),
        *([lambda a: a == "error"]),
        *([lambda a: a == "-n"]),
        *([lambda a: a == "-i"]),
        *([lambda a: a == str(source)]),
        *([lambda a: a == "-vn"]),
        *([lambda a: a == "-ac"]),
        *([lambda a: a == str(TARGET_CHANNELS)]),
        *([lambda a: a == "-ar"]),
        *([lambda a: a == str(TARGET_SAMPLE_RATE_HZ)]),
        *([lambda a: a == "-f"]),
        *([lambda a: a == "wav"]),
        lambda a: a.endswith(".wav"),
    ).runs(_write_temporary)

    extraction = _extractor().extract_to_file(source, destination)

    assert extraction.path == destination
    assert extraction.payload is None
    assert extraction.sample_rate_hz == TARGET_SAMPLE_RATE_HZ
    assert extraction.channels == TARGET_CHANNELS
    assert destination.read_bytes() == b"RIFF"
    assert not pathlib.Path(captured["temporary"]).exists()


def test_extract_to_file_leaves_an_existing_destination_on_failure(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A failed extraction does not touch an existing destination file."""
    source = tmp_path / "clip.mp4"
    destination = tmp_path / "audio.wav"
    destination.write_bytes(b"original")
    cmd_mox.mock("ffmpeg").returns(stderr="decode error", exit_code=2)

    with pytest.raises(AudioExtractionError):
        _extractor().extract_to_file(source, destination)

    assert destination.read_bytes() == b"original"


def test_extract_to_file_reports_absent_audio_as_a_diagnostic(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Media with no audio stream is a diagnostic, not a failure."""
    source = tmp_path / "video-only.mp4"
    cmd_mox.mock("ffmpeg").returns(
        stderr="Output file does not contain any stream", exit_code=234
    )

    extraction = _extractor().extract_to_file(source, tmp_path / "audio.wav")

    assert extraction.has_audio is False
    assert extraction.path is None
    assert not (tmp_path / "audio.wav").exists()


def test_extract_to_bytes_reports_absent_audio_as_a_diagnostic(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """The byte route reports absent audio as a diagnostic too."""
    cmd_mox.mock("ffmpeg").returns(
        stderr="Output file does not contain any stream", exit_code=234
    )

    extraction = _extractor().extract_to_bytes(tmp_path / "video-only.mp4")

    assert extraction.has_audio is False
    assert extraction.payload is None


def test_extract_to_bytes_builds_the_documented_vector(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Piped extraction writes raw little-endian PCM to stdout."""
    source = tmp_path / "clip.mp4"
    cmd_mox.mock("ffmpeg").with_args(
        "-nostdin",
        "-v",
        "error",
        "-n",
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


def test_extract_to_bytes_reports_a_non_zero_exit(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A piped extraction that fails carries a text diagnostic outcome."""
    cmd_mox.mock("ffmpeg").returns(stderr="decode error", exit_code=2)

    with pytest.raises(AudioExtractionError) as excinfo:
        _extractor().extract_to_bytes(tmp_path / "clip.mp4")

    assert excinfo.value.outcome is not None
    assert excinfo.value.outcome.exit_code == 2
    assert "decode error" in excinfo.value.outcome.stderr


def test_extract_reports_a_command_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A runner failure becomes an extraction error that chains its cause."""
    from beatcue.adapters.outbound import media_ffmpeg_audio as module
    from beatcue.domain.command_errors import CommandSpawnError

    class _FailingRunner:
        """A runner whose text route always fails to start."""

        def run(self, request: object) -> object:
            """Raise the spawn failure under test."""
            program, reason = "ffmpeg", "permission denied"
            raise CommandSpawnError(program, reason)

        def run_bytes(self, request: object) -> object:
            """Fail: this route must not touch byte mode."""
            msg = "bytes mode is not used by this route"
            raise AssertionError(msg)

    extractor = FfmpegAudioExtractor(typ.cast("CommandRunner", _FailingRunner()))

    with pytest.raises(AudioExtractionError) as excinfo:
        extractor.extract_to_file(tmp_path / "clip.mp4", tmp_path / "a.wav")

    assert excinfo.value.failure is module.MediaFailure.COMMAND


def test_extract_to_bytes_wraps_a_command_failure(tmp_path: pathlib.Path) -> None:
    """A failing runner on the byte route becomes an extraction error."""
    from beatcue.domain.command_errors import CommandSpawnError

    class _FailingRunner:
        """A runner whose byte route always fails to start."""

        def run(self, request: object) -> object:
            """Fail: this route must not touch text mode."""
            msg = "text mode is not used by this route"
            raise AssertionError(msg)

        def run_bytes(self, request: object) -> object:
            """Raise the spawn failure under test."""
            program, reason = "ffmpeg", "permission denied"
            raise CommandSpawnError(program, reason)

    extractor = FfmpegAudioExtractor(typ.cast("CommandRunner", _FailingRunner()))

    with pytest.raises(AudioExtractionError) as excinfo:
        extractor.extract_to_bytes(tmp_path / "clip.mp4")

    assert excinfo.value.failure is MediaFailure.COMMAND


def test_extract_to_file_cleans_up_a_partial_file_when_audio_is_absent(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A no-audio result removes any partial temporary file it created."""
    source = tmp_path / "video-only.mp4"
    created: list[str] = []

    def _write_partial(invocation: Invocation) -> tuple[str, str, int]:
        """Create a partial temporary file, then report absent audio."""
        temporary = invocation.args[-1]
        pathlib.Path(temporary).write_bytes(b"partial")
        created.append(temporary)
        return ("", "Output file does not contain any stream", 234)

    cmd_mox.mock("ffmpeg").runs(_write_partial)

    extraction = _extractor().extract_to_file(source, tmp_path / "audio.wav")

    assert extraction.has_audio is False
    assert created, "the mock should have created a temporary file"
    assert not pathlib.Path(created[0]).exists()


def test_extract_does_not_mistake_a_filename_for_absent_audio(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A file named after the diagnostic phrase is not treated as no-audio."""
    cmd_mox.mock("ffmpeg").returns(
        stderr=(
            "Error opening output file does not contain any stream.mp4.\n"
            "Error opening output files: Invalid argument\n"
        ),
        exit_code=1,
    )

    with pytest.raises(AudioExtractionError):
        _extractor().extract_to_bytes(tmp_path / "does not contain any stream.mp4")


def test_extract_recognises_the_context_tagged_diagnostic(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Ffmpeg's real, context-tagged diagnostic is still recognised."""
    cmd_mox.mock("ffmpeg").returns(
        stderr=(
            "[out#0/wav @ 0x55] Output file does not contain any stream\n"
            "Error opening output file x.wav.\n"
        ),
        exit_code=1,
    )

    extraction = _extractor().extract_to_bytes(tmp_path / "clip.mp4")

    assert extraction.has_audio is False
