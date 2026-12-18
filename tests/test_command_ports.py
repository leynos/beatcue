"""Behavioural tests for the domain command port and its composition root.

The port protocols are structural, so these tests check that the adapters the
composition root returns actually satisfy them at run time, and that the
approved catalogue is what the runner enforces. They use a fake runner for the
port contract and the real composition root for the wiring, so neither test
starts a process.
"""

from __future__ import annotations

import pathlib
import typing as typ

import pytest

from beatcue.adapters.outbound.commands_catalogue import (
    APPROVED_PROGRAMS,
    FFMPEG,
    FFPROBE,
    build_catalogue,
)
from beatcue.adapters.outbound.media_ffmpeg_audio import FfmpegAudioExtractor
from beatcue.adapters.outbound.media_ffprobe import FfprobeMediaProbe
from beatcue.config.compose import compose_media_adapters
from beatcue.domain.command_errors import CommandTimeoutError
from beatcue.domain.media_errors import MediaProbeError
from beatcue.domain.ports import (
    AudioExtractor,
    BytesCommandOutcome,
    CommandOutcome,
    CommandRequest,
    CommandRunner,
    MediaProbe,
)

if typ.TYPE_CHECKING:
    from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner

REQUEST = CommandRequest("ffprobe", ("-version",), 5.0)


class _OutcomeCommon(typ.TypedDict):
    """Recorded fields shared by the fake text and byte outcomes."""

    program: str
    argv: tuple[str, ...]
    cwd: pathlib.Path | None
    environment_keys: tuple[str, ...]
    timeout_seconds: float
    exit_code: int
    duration_seconds: float
    resolved_path: str | None


def _common_outcome(request: CommandRequest) -> _OutcomeCommon:
    """Return the shared recorded fields for a fake successful outcome."""
    return {
        "program": request.program,
        "argv": request.argv,
        "cwd": request.cwd,
        "environment_keys": tuple(sorted(request.environment or {})),
        "timeout_seconds": request.timeout_seconds,
        "exit_code": 0,
        "duration_seconds": 0.01,
        "resolved_path": None,
    }


class _FakeRunner:
    """A runner that records requests and returns a canned outcome."""

    def __init__(self) -> None:
        """Create an empty request log."""
        self.requests: list[CommandRequest] = []

    def run(self, request: CommandRequest) -> CommandOutcome:
        """Record ``request`` and return a successful text outcome."""
        self.requests.append(request)
        return CommandOutcome(**_common_outcome(request), stdout="{}", stderr="")

    def run_bytes(self, request: CommandRequest) -> BytesCommandOutcome:
        """Record ``request`` and return a successful byte outcome."""
        self.requests.append(request)
        return BytesCommandOutcome(**_common_outcome(request), stdout=b"", stderr=b"")


def test_fake_runner_satisfies_the_command_runner_port() -> None:
    """The port is structural, so an adapter needs no explicit base class."""
    runner: CommandRunner = _FakeRunner()

    outcome = runner.run(REQUEST)

    assert outcome.succeeded
    assert outcome.argv == ("-version",)
    assert hasattr(runner, "run_bytes")


def test_compose_media_adapters_returns_port_implementations() -> None:
    """The composition root returns objects that satisfy every media port."""
    adapters = compose_media_adapters()
    runner: CommandRunner = adapters.command_runner
    probe: MediaProbe = adapters.media_probe
    extractor: AudioExtractor = adapters.audio_extractor

    assert isinstance(adapters.media_probe, FfprobeMediaProbe)
    assert isinstance(adapters.audio_extractor, FfmpegAudioExtractor)
    assert callable(runner.run)
    assert callable(runner.run_bytes)
    assert callable(probe.probe)
    assert callable(extractor.extract_to_file)
    assert callable(extractor.extract_to_bytes)


def test_composed_runner_enforces_the_approved_catalogue() -> None:
    """The runner from the composition root carries the approved programs."""
    adapters = compose_media_adapters()
    runner = typ.cast("CuprumCommandRunner", adapters.command_runner)

    assert FFPROBE in runner.catalogue.allowlist
    assert FFMPEG in runner.catalogue.allowlist


def test_build_catalogue_lists_only_the_approved_programs() -> None:
    """A default catalogue allows exactly ffprobe and ffmpeg."""
    catalogue = build_catalogue()

    assert catalogue.allowlist == frozenset({"ffprobe", "ffmpeg"})
    assert set(APPROVED_PROGRAMS) == {FFPROBE, FFMPEG}


def test_extended_catalogue_adds_explicitly_approved_programs() -> None:
    """An extra program is approved only when the caller names it."""
    from cuprum import Program

    catalogue = build_catalogue(extra_programs=(Program("nixie"),))

    assert "nixie" in catalogue.allowlist
    assert "curl" not in catalogue.allowlist


def test_timeout_error_carries_partial_output() -> None:
    """A timeout error exposes the deadline and any partial streams."""
    error = CommandTimeoutError("ffmpeg", 1.5, stdout="frame=1\n", stderr="")

    assert error.program == "ffmpeg"
    assert error.timeout_seconds == pytest.approx(1.5)
    assert error.stdout == "frame=1\n"
    assert "1.5s" in str(error)


def test_probe_uses_the_injected_runner() -> None:
    """The probe adapter builds the documented vector on the injected runner."""
    runner = _FakeRunner()
    probe = FfprobeMediaProbe(runner)

    with pytest.raises(MediaProbeError, match="no usable duration"):
        probe.probe(pathlib.Path("clip.mp4"))

    (request,) = runner.requests
    assert request.program == "ffprobe"
    assert "-of" in request.argv
    assert "json" in request.argv
    assert "-show_entries" in request.argv
    assert str(pathlib.Path("clip.mp4").resolve()) == request.argv[-1]


def test_spawn_error_names_the_program_and_reason() -> None:
    """A spawn error records both the program and the operating-system reason."""
    from beatcue.domain.command_errors import CommandSpawnError

    error = CommandSpawnError("ffmpeg", "Permission denied")

    assert error.program == "ffmpeg"
    assert error.reason == "Permission denied"
    assert "Permission denied" in str(error)
