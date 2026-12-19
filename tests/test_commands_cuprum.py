"""CmdMox tests for the Cuprum-backed command runner.

These tests replace `ffprobe` and `ffmpeg` with CmdMox shims, so they verify
the exact argument vector BeatCue builds without running a real media tool.
Real-process behaviour is covered separately in
``test_media_real_process.py``, so the mocks and the tool never
merely validate one another.

CmdMox intercepts commands through a shim found on `PATH`. The runner closes
the child's stdin explicitly, which the shim needs in order to report an
invocation instead of waiting on the parent's terminal.
"""

from __future__ import annotations

import errno
import pathlib
import typing as typ

import pytest

from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.domain.command_errors import (
    CommandRunnerContextError,
    CommandSpawnError,
    CommandTimeoutError,
    ExecutableNotFoundError,
    InvalidCommandRequestError,
    UnapprovedProgramError,
)
from beatcue.domain.ports import CommandRequest

if typ.TYPE_CHECKING:
    from cmd_mox import CmdMox


TIMEOUT = 10.0


def _runner() -> CuprumCommandRunner:
    """Return a runner over BeatCue's production catalogue."""
    return CuprumCommandRunner()


def test_run_verifies_the_exact_argument_vector(cmd_mox: CmdMox) -> None:
    """A successful run records the program, argv, and captured streams."""
    cmd_mox.mock("ffprobe").with_args(
        "-v", "error", "-show_format", "clip.mp4"
    ).returns(stdout="probe-output", stderr="", exit_code=0)

    outcome = _runner().run(
        CommandRequest(
            "ffprobe",
            ("-v", "error", "-show_format", "clip.mp4"),
            TIMEOUT,
        )
    )

    assert outcome.succeeded
    assert outcome.argv == ("-v", "error", "-show_format", "clip.mp4")
    assert outcome.stdout == "probe-output"
    assert outcome.exit_code == 0
    assert outcome.duration_seconds >= 0.0


def test_run_records_environment_keys_without_values(
    cmd_mox: CmdMox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The overlay reaches the child, while the outcome names keys only."""
    # A parent variable of the same name would otherwise satisfy the journal
    # assertion even if the adapter dropped the overlay.
    monkeypatch.setenv("BEATCUE_TOKEN", "inherited-from-parent-should-not-reach")
    cmd_mox.mock("ffprobe").returns(stdout="ok")
    overlay = {"BEATCUE_TOKEN": "s3cret"}

    outcome = _runner().run(
        CommandRequest(
            "ffprobe",
            ("-v", "error"),
            TIMEOUT,
            environment=overlay,
        )
    )

    # CmdMox's `with_env()` injects a variable rather than observing what the
    # caller passed, so the shim-captured environment is the witness here.
    assert cmd_mox.journal[0].env["BEATCUE_TOKEN"] == overlay["BEATCUE_TOKEN"]
    assert outcome.environment_keys == ("BEATCUE_TOKEN",)
    assert "s3cret" not in repr(outcome)


def test_run_records_the_working_directory(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """The recorded outcome carries the working directory the caller chose."""
    cmd_mox.mock("ffprobe").returns(stdout="ok")

    outcome = _runner().run(
        CommandRequest("ffprobe", ("-v", "error"), TIMEOUT, cwd=tmp_path)
    )

    assert outcome.cwd == tmp_path


def test_run_passes_standard_input_to_the_child(cmd_mox: CmdMox) -> None:
    """Caller-supplied text reaches the child's standard input."""
    cmd_mox.mock("ffprobe").with_stdin("payload").returns(stdout="ok")

    outcome = _runner().run(
        CommandRequest("ffprobe", (), TIMEOUT, stdin_text="payload")
    )

    assert outcome.succeeded


def test_run_reports_a_non_zero_exit_as_an_outcome(cmd_mox: CmdMox) -> None:
    """A non-zero exit is a result, not an exception."""
    cmd_mox.mock("ffprobe").returns(stderr="bad media", exit_code=3)

    outcome = _runner().run(CommandRequest("ffprobe", (), TIMEOUT))

    assert not outcome.succeeded
    assert outcome.exit_code == 3
    assert outcome.stderr == "bad media"


def test_run_rejects_a_program_outside_the_catalogue() -> None:
    """An uncatalogued program is refused before a command is built."""
    request = CommandRequest("curl", ("example.com",), TIMEOUT)

    with pytest.raises(UnapprovedProgramError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "curl"


def test_run_reports_a_missing_binary_without_exposing_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A missing program is unavailable and its error hides environment values."""
    empty_path = tmp_path / "empty-bin"
    empty_path.mkdir()
    monkeypatch.setenv("PATH", str(empty_path))
    request = CommandRequest(
        "ffprobe",
        ("-version",),
        TIMEOUT,
        environment={"BEATCUE_TOKEN": "s3cret"},
    )

    with pytest.raises(ExecutableNotFoundError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"
    assert excinfo.value.request.environment == {"BEATCUE_TOKEN": "s3cret"}
    assert "s3cret" not in str(excinfo.value)
    assert "s3cret" not in repr(excinfo.value)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param((b"#!/bin/sh\n", 0o644, errno.EACCES), id="non-executable"),
        pytest.param((b"not-executable\n", 0o755, errno.ENOEXEC), id="exec-format"),
    ],
)
def test_run_reports_an_unusable_program_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    case: tuple[bytes, int, int],
) -> None:
    """A non-executable or malformed program is an unavailable dependency."""
    contents, mode, expected_errno = case
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    program = bin_dir / "ffprobe"
    program.write_bytes(contents)
    program.chmod(mode)
    monkeypatch.setenv("PATH", str(bin_dir))
    request = CommandRequest("ffprobe", (), TIMEOUT)

    with pytest.raises(ExecutableNotFoundError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"
    assert getattr(excinfo.value.__cause__, "errno", None) == expected_errno


def test_run_reports_a_spawn_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """An operating-system start failure becomes the domain spawn error."""
    import beatcue.adapters.outbound.commands_cuprum as module

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise the operating-system failure the adapter must translate."""
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(module.CuprumCommandRunner, "_run_text", fail)
    request = CommandRequest("ffprobe", (), TIMEOUT)

    with pytest.raises(CommandSpawnError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"
    assert "Too many open files" in str(excinfo.value)


def test_run_reports_an_inaccessible_working_directory_as_spawn_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """An inaccessible cwd stays a spawn error, not an unavailable tool."""
    import beatcue.adapters.outbound.commands_cuprum as module

    denied = tmp_path / "denied"
    denied.mkdir()

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise the permission failure Python reports for a blocked cwd."""
        raise PermissionError(errno.EACCES, "Permission denied", str(denied))

    monkeypatch.setattr(module.CuprumCommandRunner, "_run_text", fail)
    request = CommandRequest("ffprobe", (), TIMEOUT, cwd=denied)

    with pytest.raises(CommandSpawnError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"
    assert "Permission denied" in str(excinfo.value)


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("inf"), float("nan")])
def test_run_rejects_a_non_positive_or_non_finite_timeout(
    timeout: float,
) -> None:
    """Every command must carry an explicit, finite, positive deadline."""
    request = CommandRequest("ffprobe", (), timeout)

    with pytest.raises(InvalidCommandRequestError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"


def test_run_rejects_a_none_timeout() -> None:
    """A missing deadline is the documented domain error, not a TypeError."""
    missing: typ.Any = None
    request = CommandRequest("ffprobe", (), missing)
    with pytest.raises(InvalidCommandRequestError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"


def test_run_reports_a_missing_working_directory_as_a_spawn_error() -> None:
    """A nonexistent cwd is a spawn error, not a missing executable."""
    request = CommandRequest(
        "ffprobe",
        ("-version",),
        TIMEOUT,
        cwd=pathlib.Path("/nonexistent-working-directory-xyz"),
    )

    with pytest.raises(CommandSpawnError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"


def test_run_translates_a_running_event_loop_refusal() -> None:
    """A synchronous run inside a running loop becomes a domain error."""
    import cuprum
    from cuprum import CommandResult

    class _LoopBoundRunner(CuprumCommandRunner):
        """A runner whose Cuprum call reports a running event loop."""

        def _run_text(self, request: CommandRequest) -> CommandResult:
            """Raise Cuprum's running-loop error."""
            raise cuprum.RunningEventLoopError(
                entry_point="run_sync()", async_alternative="run()"
            )

    request = CommandRequest("ffprobe", (), TIMEOUT)

    with pytest.raises(CommandRunnerContextError) as excinfo:
        _LoopBoundRunner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"
    assert isinstance(excinfo.value.__cause__, cuprum.RunningEventLoopError)


@pytest.mark.media_tools
def test_timeout_terminates_the_child_and_reports_partial_output(
    require_media_tools: None,
) -> None:
    """A run that exceeds its deadline raises with the partial streams."""
    runner = _runner()
    request = CommandRequest(
        "ffmpeg",
        (
            "-nostdin",
            "-v",
            "error",
            "-re",
            "-progress",
            "pipe:1",
            "-nostats",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=60",
            "-f",
            "null",
            "-",
        ),
        # Five seconds leaves headroom for process start-up when the parallel
        # suite loads the host; the child still runs far longer than the
        # deadline.
        5.0,
    )

    with pytest.raises(CommandTimeoutError) as excinfo:
        runner.run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffmpeg"
    assert excinfo.value.program == "ffmpeg"
    assert excinfo.value.timeout_seconds == pytest.approx(5.0)
    assert "frame=" in (excinfo.value.stdout or "")


@pytest.mark.media_tools
def test_run_bytes_returns_the_child_bytes(
    require_media_tools: None,
) -> None:
    """A byte-exact run captures raw PCM without decoding it."""
    outcome = _runner().run_bytes(
        CommandRequest(
            "ffmpeg",
            (
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.1",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "-",
            ),
            TIMEOUT,
        )
    )

    assert outcome.succeeded
    assert len(outcome.stdout) == 3_200
    assert outcome.stdout != b""


def test_run_handles_a_result_without_captured_streams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit-options result with capture off reports empty streams."""
    from cuprum import CommandResult, Program

    plain = CommandResult(
        program=Program("ffprobe"),
        argv=("-version",),
        exit_code=0,
        pid=0,
        stdout=None,
        stderr=None,
        started_at=0.0,
        duration=0.0,
        max_rss_bytes=None,
        user_cpu_seconds=None,
        system_cpu_seconds=None,
        resolved_path=None,
        relay_fallbacks=(),
        captures=(),
    )

    class _PlainRunner(CuprumCommandRunner):
        """A runner that returns a capture-disabled result."""

        def _run_text(self, request: CommandRequest) -> CommandResult:
            """Return the canned capture-disabled result."""
            return plain

    outcome = _PlainRunner().run(CommandRequest("ffprobe", ("-version",), TIMEOUT))

    assert not outcome.stdout
    assert not outcome.stderr
