"""Cuprum-backed implementation of the domain ``CommandRunner`` port.

This adapter is the only place in BeatCue that may start an external process.
It converts a domain :class:`~beatcue.domain.ports.CommandRequest` into a
Cuprum `SafeCmd`, runs it under an explicit deadline, and converts the
resulting result back into a domain outcome. Cuprum's own types never leave
this module.

Four decisions are worth stating explicitly:

- **Programs are catalogued, not free strings.** Every request is resolved
  against the approved catalogue; an unknown program fails while the command
  is built, before any process exists.
- **Stdin is always explicit.** Cuprum leaves a child's stdin inherited when no
  source is given, so a tool that reads stdin (or, under test, a CmdMox shim)
  can hang until its deadline. The adapter always supplies either caller text
  or an empty payload, so every run closes the child's stdin.
- **Environment values are never recorded.** The recorded overlay is the
  sorted tuple of keys only, matching the design's "keys, not values" rule.
- **Two capture modes.** :meth:`run` returns decoded text;
  :meth:`run_bytes` returns the child's own bytes for audio and frame
  payloads. A caller that wants a large payload on disk names an output file
  in the tool's own arguments, so the bytes never enter the parent's heap.
"""

from __future__ import annotations

import errno
import math
import typing as typ

from cuprum import (
    BytesCommandResult,
    CapturedResult,
    CommandResult,
    ExecutionContext,
    Program,
    ProgramCatalogue,
    RunningEventLoopError,
    SafeCmd,
    StdinInput,
    TimeoutExpired,
    UnknownProgramError,
    sh,
)

from beatcue.adapters.outbound.commands_catalogue import build_catalogue
from beatcue.domain.command_errors import (
    CommandRunnerContextError,
    CommandSpawnError,
    CommandTimeoutError,
    ExecutableNotFoundError,
    InvalidCommandRequestError,
    UnapprovedProgramError,
)
from beatcue.domain.ports import BytesCommandOutcome, CommandOutcome, CommandRequest

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

# Cuprum waits this long after a termination request before it kills the child.
# Half a second is Cuprum's own default and is short enough that a cancelled
# extraction is reclaimed promptly.
DEFAULT_CANCEL_GRACE_SECONDS = 0.5


class _OutcomeCommon(typ.TypedDict):
    """Recorded fields shared by text and byte-exact command outcomes."""

    program: str
    argv: tuple[str, ...]
    cwd: pathlib.Path | None
    environment_keys: tuple[str, ...]
    timeout_seconds: float
    exit_code: int
    duration_seconds: float
    resolved_path: str | None


class CuprumCommandRunner:
    """Run approved external commands through Cuprum.

    The runner holds no per-run state, so one instance may be shared by the
    composition root and called from several threads. Cuprum's synchronous
    entry points create their own event loop, so a run must not be started
    from inside a coroutine.
    """

    def __init__(
        self,
        catalogue: ProgramCatalogue | None = None,
        *,
        cancel_grace_seconds: float = DEFAULT_CANCEL_GRACE_SECONDS,
    ) -> None:
        """Create a runner over an approved program catalogue.

        Parameters
        ----------
        catalogue:
            The approved programs. Defaults to BeatCue's own catalogue.
        cancel_grace_seconds:
            How long Cuprum waits after a termination request before it
            escalates to a kill.
        """
        self._catalogue = catalogue if catalogue is not None else build_catalogue()
        self._cancel_grace = cancel_grace_seconds

    @property
    def catalogue(self) -> ProgramCatalogue:
        """The approved catalogue this runner enforces."""
        return self._catalogue

    def run(self, request: CommandRequest) -> CommandOutcome:
        """Run ``request`` and return its recorded text outcome.

        Parameters
        ----------
        request:
            The program, argument vector, deadline, and optional working
            directory, environment overlay, and standard input.

        Returns
        -------
        CommandOutcome
            The recorded result, including exit code and captured streams.

        Raises
        ------
        UnapprovedProgramError
            If the program is not in the approved catalogue.
        ExecutableNotFoundError
            If the approved program is not installed.
        CommandSpawnError
            If the process could not be started for another reason.
        CommandTimeoutError
            If the deadline expired; partial output is carried on the error.
        CommandRunnerContextError
            If called from inside a running event loop.
        """
        result = _translate_failures(request, lambda: self._run_text(request))
        # A CapturedResult always carries strings; an explicit-options
        # CommandResult may have disabled capture, so an absent stream is "".
        if isinstance(result, CapturedResult):
            stdout, stderr = result.stdout, result.stderr
        else:
            stdout, stderr = result.stdout or "", result.stderr or ""
        return CommandOutcome(
            **_outcome_common(request, result),
            stdout=stdout,
            stderr=stderr,
        )

    def run_bytes(self, request: CommandRequest) -> BytesCommandOutcome:
        """Run ``request`` and return its byte-exact outcome.

        Parameters
        ----------
        request:
            The program, argument vector, deadline, and optional working
            directory, environment overlay, and standard input.

        Returns
        -------
        BytesCommandOutcome
            The recorded result carrying the child's own bytes.

        Raises
        ------
        UnapprovedProgramError
            If the program is not in the approved catalogue.
        ExecutableNotFoundError
            If the approved program is not installed.
        CommandSpawnError
            If the process could not be started for another reason.
        CommandTimeoutError
            If the deadline expired; partial output is carried on the error.
        CommandRunnerContextError
            If called from inside a running event loop.
        """
        result = _translate_failures(request, lambda: self._run_bytes(request))
        return BytesCommandOutcome(
            **_outcome_common(request, result),
            stdout=result.stdout or b"",
            stderr=result.stderr or b"",
        )

    def _run_text(self, request: CommandRequest) -> CapturedResult | CommandResult:
        """Run ``request`` through Cuprum's text entry point."""
        return self._build(request).run_sync(
            timeout=request.timeout_seconds,
            context=self._context(request),
            stdin=StdinInput(text=request.stdin_text or ""),
        )

    def _run_bytes(self, request: CommandRequest) -> BytesCommandResult:
        """Run ``request`` through Cuprum's byte-exact entry point."""
        return self._build(request).run_bytes_sync(
            timeout=request.timeout_seconds,
            context=self._context(request),
            stdin=StdinInput(text=request.stdin_text or ""),
        )

    def _context(self, request: CommandRequest) -> ExecutionContext:
        """Build the per-run execution context for ``request``."""
        return ExecutionContext(
            cwd=request.cwd,
            env=dict(request.environment or {}),
            cancel_grace=self._cancel_grace,
        )

    def _build(self, request: CommandRequest) -> SafeCmd:
        """Resolve ``request`` into a Cuprum command under the catalogue.

        Raises
        ------
        UnapprovedProgramError
            If the program is not in the catalogue. Refusing here means a typo
            or an unexpected helper never becomes a process.
        """
        _require_explicit_timeout(request)
        try:
            builder = sh.make(Program(request.program), catalogue=self._catalogue)
        except UnknownProgramError as exc:
            error = UnapprovedProgramError(request.program).attach_request(request)
            raise error from exc
        return builder(*request.argv)


def _outcome_common(
    request: CommandRequest, result: CommandResult | BytesCommandResult
) -> _OutcomeCommon:
    """Return the outcome fields shared by Cuprum text and byte results."""
    return {
        "program": request.program,
        "argv": tuple(result.argv),
        "cwd": request.cwd,
        "environment_keys": tuple(sorted(request.environment or {})),
        "timeout_seconds": request.timeout_seconds,
        "exit_code": result.exit_code,
        "duration_seconds": float(result.duration),
        "resolved_path": result.resolved_path,
    }


def _require_explicit_timeout(request: CommandRequest) -> None:
    """Reject a request whose deadline is not a finite positive number.

    Raises
    ------
    InvalidCommandRequestError
        If the timeout is not a finite, positive value. The message names the
        program so a caller can find the offending request.
    """
    timeout = request.timeout_seconds
    # `math.isfinite(None)` raises TypeError, so a missing value is rejected
    # first: a caller that omitted the deadline must still receive the
    # documented domain error, not a raw TypeError from the guard itself.
    if timeout is None:
        error = InvalidCommandRequestError(request.program, timeout)
        raise error.attach_request(request)
    if not math.isfinite(timeout) or timeout <= 0:
        error = InvalidCommandRequestError(request.program, timeout)
        raise error.attach_request(request)


def _run_command[ResultT](
    request: CommandRequest, command: cabc.Callable[[], ResultT]
) -> ResultT:
    """Run ``command``, rejecting calls made inside a running event loop."""
    try:
        return command()
    except RunningEventLoopError as exc:
        error = CommandRunnerContextError(request.program).attach_request(request)
        raise error from exc


def _timeout_error(request: CommandRequest, exc: TimeoutExpired) -> CommandTimeoutError:
    """Build the domain timeout error for a Cuprum timeout."""
    return CommandTimeoutError(
        request.program,
        request.timeout_seconds,
        stdout=_as_text(exc.output),
        stderr=_as_text(exc.stderr),
    ).attach_request(request)


def _is_working_directory_failure(request: CommandRequest, exc: OSError) -> bool:
    """Return whether a start failure belongs to the request's working directory.

    Python reports a failed ``chdir`` with the directory as the exception
    filename, while a missing or non-executable program is reported under the
    program's name. The filename check keeps an inaccessible working directory
    from being misreported as an unusable executable.
    """
    if request.cwd is None:
        return False
    cwd = str(request.cwd)
    if exc.filename == cwd:
        return True
    # A relative cwd may be reported verbatim, and a resolved absolute path may
    # be reported instead; neither changes which path the request named.
    return exc.filename is not None and (
        str(exc.filename) == cwd or str(request.cwd.resolve()) == str(exc.filename)
    )


def _is_unusable_executable(exc: OSError) -> bool:
    """Return whether an OS failure means the approved program cannot execute."""
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, FileNotFoundError):
        return True
    return exc.errno == errno.ENOEXEC


def _start_error(
    request: CommandRequest, exc: OSError
) -> CommandSpawnError | ExecutableNotFoundError:
    """Translate an OS start failure into the domain's structural error."""
    if _is_working_directory_failure(request, exc):
        return CommandSpawnError(
            request.program, exc.strerror or str(exc)
        ).attach_request(request)
    if _is_unusable_executable(exc):
        return ExecutableNotFoundError(request.program).attach_request(request)
    return CommandSpawnError(request.program, exc.strerror or str(exc)).attach_request(
        request
    )


def _translate_failures[ResultT](
    request: CommandRequest, command: cabc.Callable[[], ResultT]
) -> ResultT:
    """Run ``command``, translating Cuprum failures into domain errors."""
    try:
        return _run_command(request, command)
    except TimeoutExpired as exc:
        raise _timeout_error(request, exc) from exc
    except OSError as exc:
        raise _start_error(request, exc) from exc


def _as_text(value: str | bytes | None) -> str | None:
    """Normalize a Cuprum partial stream to text or ``None``."""
    if value is None or isinstance(value, str):
        return value
    return value.decode("utf-8", errors="replace")
