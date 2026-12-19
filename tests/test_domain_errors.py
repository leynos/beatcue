"""Tests for the domain error hierarchy and error families."""

from __future__ import annotations

import pathlib

import pytest

from beatcue.domain import errors
from beatcue.domain.command_errors import (
    CommandError,
    CommandNotAllowedError,
    CommandRunnerContextError,
    CommandTimeoutError,
    CommandUnavailableError,
    ExecutableNotFoundError,
    UnapprovedProgramError,
)
from beatcue.domain.media_errors import (
    AudioExtractionError,
    FailureDetail,
    MediaFailure,
    MediaProbeError,
)
from beatcue.domain.ports import CommandRequest


def test_error_families_share_the_domain_base() -> None:
    """Every structured family derives from BeatCueError."""
    assert issubclass(errors.InvalidDomainValueError, errors.BeatCueError)
    assert issubclass(errors.InvalidDomainValueError, ValueError)
    assert issubclass(errors.DependencyUnavailableError, errors.BeatCueError)
    assert issubclass(errors.InputMediaError, errors.BeatCueError)
    assert issubclass(errors.OutputError, errors.BeatCueError)
    assert issubclass(errors.OutputExistsError, errors.OutputError)
    assert issubclass(CommandError, errors.BeatCueError)
    assert issubclass(MediaProbeError, errors.InputMediaError)
    assert issubclass(AudioExtractionError, errors.InputMediaError)


def test_command_error_aliases_preserve_existing_types() -> None:
    """The plan's command error names resolve to the established classes."""
    assert ExecutableNotFoundError is CommandUnavailableError
    assert CommandNotAllowedError is UnapprovedProgramError
    assert issubclass(CommandUnavailableError, errors.DependencyUnavailableError)
    assert issubclass(UnapprovedProgramError, CommandError)


def test_missing_program_error_records_its_program() -> None:
    """A missing-program error exposes the program name and family."""
    request = CommandRequest("ffprobe", ("-version",), 2.0)
    error = CommandUnavailableError("ffprobe").attach_request(request)

    assert error.request is request
    assert error.request.program == "ffprobe"
    assert error.program == "ffprobe"
    assert "ffprobe" in str(error)
    assert isinstance(error, errors.DependencyUnavailableError)


def test_command_error_preserves_request_without_rendering_environment() -> None:
    """A command error keeps its request but omits environment values."""
    request = CommandRequest(
        "ffprobe",
        ("-version",),
        2.0,
        environment={"BEATCUE_TOKEN": "s3cret"},
    )
    error = CommandTimeoutError("ffprobe", 2.0).attach_request(request)

    assert error.request is request
    assert error.request.program == "ffprobe"
    assert "s3cret" not in str(error)
    assert "s3cret" not in repr(error)


def test_every_command_error_subclass_retains_a_request() -> None:
    """The request-bearing contract covers every command error family."""
    request = CommandRequest("ffprobe", (), 2.0)
    errors = (
        CommandTimeoutError("ffprobe", 2.0),
        CommandUnavailableError("ffprobe"),
        CommandRunnerContextError("ffprobe"),
    )

    for error in errors:
        assert error.request is None
        assert error.attach_request(request) is error
        assert error.request is request


def test_timeout_error_carries_partial_streams() -> None:
    """A timeout preserves its deadline and partial output."""
    error = CommandTimeoutError("ffmpeg", 2.0, stdout="frame=1", stderr="warn")

    assert error.program == "ffmpeg"
    assert error.timeout_seconds == pytest.approx(2.0)
    assert error.stdout == "frame=1"
    assert error.stderr == "warn"


def test_context_error_names_the_program() -> None:
    """The running-loop error names the refused program."""
    error = CommandRunnerContextError("ffprobe")

    assert error.program == "ffprobe"
    assert "event loop" in str(error)


def test_frame_sampling_error_records_source_reason_and_outcome() -> None:
    """Frame sampling errors carry their context."""
    error = errors.FrameSamplingError(pathlib.Path("clip.mp4"), "bad frame")

    assert error.source == pathlib.Path("clip.mp4")
    assert error.reason == "bad frame"
    assert error.outcome is None
    assert "bad frame" in str(error)


def test_empty_frame_stream_error_records_source() -> None:
    """An empty stream error names its source when provided."""
    error = errors.EmptyFrameStreamError(pathlib.Path("empty.mp4"))

    assert error.source == pathlib.Path("empty.mp4")
    assert "empty.mp4" in str(error)


def test_output_exists_error_records_path() -> None:
    """An existence error exposes the refused output path."""
    error = errors.OutputExistsError(pathlib.Path("cues.vtt"))

    assert error.path == pathlib.Path("cues.vtt")
    assert "cues.vtt" in str(error)


def test_media_probe_error_records_source_reason_and_outcome() -> None:
    """A probe error exposes its source, concise reason, and outcome."""
    source = pathlib.Path("clip.mp4")
    error = MediaProbeError(
        MediaFailure.COMMAND,
        FailureDetail("ffprobe", source=source, reason="permission denied"),
    )

    assert error.source == source
    assert error.reason == "permission denied"
    assert error.outcome is None
    assert "permission denied" in str(error)


def test_media_probe_error_alias_resolves_canonical_class() -> None:
    """The errors module exposes the canonical MediaProbeError class."""
    assert errors.MediaProbeError is MediaProbeError  # type: ignore[attr-defined]
