"""Error types for the BeatCue command-execution boundary.

These exceptions belong to the domain because the application layer decides
what a failure *means*: a missing `ffprobe` is a capability problem, a
non-zero exit is a validation problem, and a deadline expiry is an operational
problem. Translating them in the adapter keeps Cuprum's own exception types
behind the port boundary.
"""

from __future__ import annotations

import typing as typ

from beatcue.domain.errors import BeatCueError, DependencyUnavailableError

if typ.TYPE_CHECKING:
    from beatcue.domain.ports import CommandRequest

__all__ = [
    "CommandError",
    "CommandNotAllowedError",
    "CommandRunnerContextError",
    "CommandSpawnError",
    "CommandTimeoutError",
    "CommandUnavailableError",
    "ExecutableNotFoundError",
    "InvalidCommandRequestError",
    "UnapprovedProgramError",
]


class CommandError(BeatCueError):
    """Base class for every command-boundary failure BeatCue distinguishes.

    Command errors retain the originating :class:`CommandRequest` so callers
    can inspect the program and policy that failed. Diagnostics render only
    safe fields such as the program and reason; request environment values are
    never included in an error message.
    """

    request: CommandRequest | None = None

    def attach_request(self, request: CommandRequest) -> typ.Self:
        """Attach the originating request and return this error.

        Parameters
        ----------
        request:
            The request whose execution failed.

        Returns
        -------
        Self
            This error, with ``request`` recorded for callers and diagnostics.
        """
        self.request = request
        return self


class InvalidCommandRequestError(CommandError):
    """A request is malformed before any process could be created.

    BeatCue requires an explicit, finite, positive deadline on every command,
    so a missing or nonsensical timeout is a caller defect rather than a tool
    failure. Rejecting it here keeps the contract in one place and before any
    side effect.
    """

    def __init__(self, program: str, timeout_seconds: float) -> None:
        """Record the program whose deadline was invalid.

        Parameters
        ----------
        program:
            The catalogued program name on the offending request.
        timeout_seconds:
            The invalid deadline the caller supplied.
        """
        super().__init__(
            f"{program!r} needs a finite positive timeout, got {timeout_seconds!r}"
        )
        self.program = program
        self.timeout_seconds = timeout_seconds


class UnapprovedProgramError(CommandError):
    """The requested program is not in BeatCue's approved catalogue.

    This is a configuration error rather than an environment one: the caller
    asked for a program BeatCue never agreed to run. It is still reported
    before any process exists.
    """

    def __init__(self, program: str) -> None:
        """Record which program was refused.

        Parameters
        ----------
        program:
            The program name that is absent from the catalogue.
        """
        super().__init__(f"program {program!r} is not in the approved catalogue")
        self.program = program


class CommandUnavailableError(DependencyUnavailableError, CommandError):
    """The approved program is missing, non-executable, or not on `PATH`.

    BeatCue maps this to a structured dependency error *before* any side
    effect, so a missing `ffprobe` is reported as a capability problem rather
    than as a malformed-media problem.
    """

    def __init__(self, program: str) -> None:
        """Record which approved program could not be resolved.

        Parameters
        ----------
        program:
            The catalogued program name that was not found or executed.
        """
        super().__init__(f"approved program {program!r} is not installed or executable")
        self.program = program


# Backward-compatible aliases for the names used before the error hierarchy
# was aligned with the walking-skeleton plan.
ExecutableNotFoundError = CommandUnavailableError
CommandNotAllowedError = UnapprovedProgramError


class CommandRunnerContextError(CommandError):
    """The synchronous runner was called from inside a running event loop."""

    def __init__(self, program: str) -> None:
        """Record which program could not be run in the caller's context.

        Parameters
        ----------
        program:
            The program the caller tried to start.
        """
        super().__init__(
            f"cannot run {program!r} synchronously inside a running event loop; "
            "call it from synchronous code or a worker thread"
        )
        self.program = program


class CommandSpawnError(CommandError):
    """A process could not be started for a reason other than an unusable tool.

    An unreadable or missing working directory, descriptor exhaustion, and
    other launch failures land here. A non-executable or missing program is
    classified as :class:`CommandUnavailableError` instead. The original
    operating-system error is preserved as ``__cause__``.
    """

    def __init__(self, program: str, reason: str) -> None:
        """Record the program and the operating system's reason.

        Parameters
        ----------
        program:
            The catalogued program name that could not start.
        reason:
            The operating system's description of the failure.
        """
        super().__init__(f"could not start {program!r}: {reason}")
        self.program = program
        self.reason = reason


class CommandTimeoutError(CommandError):
    """The run exceeded its explicit deadline and was terminated.

    Partial output captured before the deadline is preserved, because a
    diagnostic built from those bytes is often the only evidence of what the
    child was doing.
    """

    def __init__(
        self,
        program: str,
        timeout_seconds: float,
        *,
        stdout: str | None = None,
        stderr: str | None = None,
    ) -> None:
        """Record the program, its deadline, and any partial output.

        Parameters
        ----------
        program:
            The catalogued program name that timed out.
        timeout_seconds:
            The deadline that expired, in seconds.
        stdout:
            Standard output captured before termination, if capture was on.
        stderr:
            Standard error captured before termination, if capture was on.
        """
        super().__init__(f"{program!r} exceeded its {timeout_seconds:g}s timeout")
        self.program = program
        self.timeout_seconds = timeout_seconds
        self.stdout = stdout
        self.stderr = stderr
