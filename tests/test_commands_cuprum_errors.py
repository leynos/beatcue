"""Error-translation tests for the Cuprum-backed command runner.

These tests force launch and deadline failures at the adapter boundary to pin
the domain error types and request context without spawning a child.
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
    InvalidCommandRequestError,
)
from beatcue.domain.ports import CommandRequest

TIMEOUT = 10.0


def _runner() -> CuprumCommandRunner:
    """Return a runner over BeatCue's production catalogue."""
    return CuprumCommandRunner()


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


def test_run_recognises_a_resolved_working_directory_filename(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A failure naming the resolved cwd stays a spawn error."""
    import beatcue.adapters.outbound.commands_cuprum as module

    work = tmp_path / "work"
    work.mkdir()
    requested = work / ".." / "work"
    resolved = work.resolve()

    def fail(*_args: object, **_kwargs: object) -> None:
        """Report the working-directory failure under its resolved path."""
        raise FileNotFoundError(
            errno.ENOENT, "No such file or directory", str(resolved)
        )

    monkeypatch.setattr(module.CuprumCommandRunner, "_run_text", fail)
    request = CommandRequest("ffprobe", (), TIMEOUT, cwd=requested)

    with pytest.raises(CommandSpawnError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.request.program == "ffprobe"
    assert "No such file or directory" in str(excinfo.value)


def test_run_decodes_byte_timeout_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    """Byte partial output from a timeout is decoded to text for the caller."""
    import cuprum

    import beatcue.adapters.outbound.commands_cuprum as module

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise Cuprum's timeout with byte streams."""
        raise cuprum.TimeoutExpired(
            cmd="ffprobe",
            timeout=TIMEOUT,
            output=b"partial",
            stderr=b"warn\xff",
        )

    monkeypatch.setattr(module.CuprumCommandRunner, "_run_text", fail)
    request = CommandRequest("ffprobe", (), TIMEOUT)

    with pytest.raises(CommandTimeoutError) as excinfo:
        _runner().run(request)

    assert excinfo.value.request is request
    assert excinfo.value.program == "ffprobe"
    assert excinfo.value.stdout == "partial"
    assert excinfo.value.stderr == "warn\ufffd"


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
