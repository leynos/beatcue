"""`ffprobe`-backed implementation of the domain ``MediaProbe`` port.

The probe runs `ffprobe -of json` through the command runner and parses the
JSON document from **standard output only**. Standard error is diagnostic text
that ffmpeg tools write freely, including the banner and codec chatter, so it
is never treated as data. A non-zero exit, an unparseable document, or a
document missing the required fields all become a :class:`MediaProbeError`
carrying the underlying command outcome.

The adapter also records the two identities the design asks for in provenance:
the catalogued program name and the executable path actually executed.
"""

from __future__ import annotations

import typing as typ

from beatcue.adapters.outbound.media_ffprobe_parse import (
    parse_duration,
    parse_ffprobe_document,
    parse_frame_rate,
)
from beatcue.domain.command_errors import CommandError, CommandUnavailableError
from beatcue.domain.media_errors import (
    FailureDetail,
    MediaFailure,
    MediaProbeError,
)
from beatcue.domain.ports import CommandOutcome, CommandRequest, CommandRunner

if typ.TYPE_CHECKING:
    import pathlib

    from beatcue.domain.media import ProbedMedia

DEFAULT_PROBE_TIMEOUT_SECONDS = 30.0
PROGRAM = "ffprobe"

__all__ = [
    "FfprobeMediaProbe",
    "parse_duration",
    "parse_ffprobe_document",
    "parse_frame_rate",
]


class FfprobeMediaProbe:
    """Describe media by running `ffprobe -of json` through a command runner."""

    def __init__(
        self,
        runner: CommandRunner,
        *,
        timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS,
    ) -> None:
        """Create a probe over a command runner.

        Parameters
        ----------
        runner:
            The command runner every probe invocation goes through.
        timeout_seconds:
            The explicit deadline for one probe. Probing is metadata-only, so
            a generous but finite bound is right; an unset deadline is not.
        """
        self._runner = runner
        self._timeout = timeout_seconds

    def probe(self, source: pathlib.Path) -> ProbedMedia:
        """Return the media metadata for ``source``.

        Parameters
        ----------
        source:
            The local media path to probe.

        Returns
        -------
        ProbedMedia
            Duration, format name, and the streams `ffprobe` reported.

        Raises
        ------
        MediaProbeError
            If `ffprobe` is missing, exits non-zero, or reports a document
            BeatCue cannot interpret.

        Examples
        --------
        >>> probe = FfprobeMediaProbe(runner)  # doctest: +SKIP
        >>> probe.probe(Path("clip.mp4")).duration_seconds > 0  # doctest: +SKIP
        True
        """
        outcome = _run(source, self._runner, _request(source, self._timeout))
        if not outcome.succeeded:
            raise MediaProbeError(
                MediaFailure.EXIT_NON_ZERO,
                FailureDetail(PROGRAM, source=source, outcome=outcome),
            )
        return parse_ffprobe_document(outcome.stdout, source, outcome=outcome)


def _request(source: pathlib.Path, timeout_seconds: float) -> CommandRequest:
    """Return the probe request, pinned to the documented JSON output mode."""
    return CommandRequest(
        program=PROGRAM,
        argv=(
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
        ),
        timeout_seconds=timeout_seconds,
    )


def _run(
    source: pathlib.Path, runner: CommandRunner, request: CommandRequest
) -> CommandOutcome:
    """Run a probe command, converting a command failure into a probe error."""
    try:
        return runner.run(request)
    except CommandUnavailableError:
        raise
    except CommandError as exc:
        raise MediaProbeError(
            MediaFailure.COMMAND,
            FailureDetail(PROGRAM, source=source, reason=str(exc), cause=exc),
        ) from exc
