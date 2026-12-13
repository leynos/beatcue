"""`ffmpeg`-backed implementation of the domain ``AudioExtractor`` port.

Delivery decision
=================

Audio may reach the application through a pipe (``-f s16le -`` captured as
bytes) or through a file (``-f wav <path>`` written by `ffmpeg` itself). The
measurements recorded in ``docs/postmortems/cuprum-v0-2-0-beta3-adoption.md``
show the file route is slightly faster on a ten-minute reference clip and,
more importantly, keeps the payload off the parent's heap for the whole of a
long extraction. The adapter therefore offers **file-backed delivery** as the
preferred route, with piped delivery as an explicit alternative for callers
that cannot touch the filesystem.

Both routes run through the same command runner, so the executable identity,
argument vector, deadline, and exit code are recorded identically.
"""

from __future__ import annotations

import typing as typ

from beatcue.adapters.outbound.media_errors import (
    AudioExtractionError,
    FailureDetail,
    MediaFailure,
)
from beatcue.domain.command_errors import CommandError
from beatcue.domain.ports import (
    AudioExtraction,
    BytesCommandOutcome,
    CommandOutcome,
    CommandRequest,
    CommandRunner,
)

if typ.TYPE_CHECKING:
    import pathlib

DEFAULT_AUDIO_TIMEOUT_SECONDS = 600.0
PROGRAM = "ffmpeg"
TARGET_SAMPLE_RATE_HZ = 16_000
TARGET_CHANNELS = 1
SAMPLE_FORMAT = "s16le"


class FfmpegAudioExtractor:
    """Extract normalized mono PCM audio through `ffmpeg`."""

    def __init__(
        self,
        runner: CommandRunner,
        *,
        timeout_seconds: float = DEFAULT_AUDIO_TIMEOUT_SECONDS,
    ) -> None:
        """Create an extractor over a command runner.

        Parameters
        ----------
        runner:
            The command runner every extraction goes through.
        timeout_seconds:
            The explicit deadline for one extraction.
        """
        self._runner = runner
        self._timeout = timeout_seconds

    def extract_to_file(
        self, source: pathlib.Path, destination: pathlib.Path
    ) -> AudioExtraction:
        """Extract audio into ``destination`` as a WAV file.

        The caller owns ``destination`` afterwards; the adapter does not remove
        it. This is the preferred delivery route because the payload never
        enters the parent's heap.

        Parameters
        ----------
        source:
            The media path to extract from.
        destination:
            Where the WAV file is written.

        Returns
        -------
        AudioExtraction
            A file-backed extraction naming ``destination``.

        Raises
        ------
        AudioExtractionError
            If `ffmpeg` is missing or exits non-zero.
        """
        outcome = self._run(source, ("-f", "wav", str(destination)))
        _require_success(outcome, source)
        return AudioExtraction(
            path=destination,
            payload=None,
            sample_rate_hz=TARGET_SAMPLE_RATE_HZ,
            channels=TARGET_CHANNELS,
            sample_format=SAMPLE_FORMAT,
        )

    def extract_to_bytes(self, source: pathlib.Path) -> AudioExtraction:
        """Extract audio as raw little-endian PCM bytes.

        This route is for callers that must avoid the filesystem. The payload
        is held in memory for the lifetime of the extraction, so prefer
        :meth:`extract_to_file` for long inputs.

        Parameters
        ----------
        source:
            The media path to extract from.

        Returns
        -------
        AudioExtraction
            A payload-backed extraction carrying the PCM bytes.

        Raises
        ------
        AudioExtractionError
            If `ffmpeg` is missing or exits non-zero.
        """
        outcome = self._run_bytes(source, ("-f", SAMPLE_FORMAT, "-"))
        _require_success(outcome, source)
        return AudioExtraction(
            path=None,
            payload=outcome.stdout,
            sample_rate_hz=TARGET_SAMPLE_RATE_HZ,
            channels=TARGET_CHANNELS,
            sample_format=SAMPLE_FORMAT,
        )

    def _request(
        self, source: pathlib.Path, output_arguments: tuple[str, ...]
    ) -> CommandRequest:
        """Return the normalized-mono extraction request."""
        return CommandRequest(
            program=PROGRAM,
            argv=(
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
                *output_arguments,
            ),
            timeout_seconds=self._timeout,
        )

    def _run(
        self, source: pathlib.Path, output_arguments: tuple[str, ...]
    ) -> CommandOutcome:
        """Run one file-backed extraction."""
        try:
            return self._runner.run(self._request(source, output_arguments))
        except CommandError as exc:
            raise AudioExtractionError(
                MediaFailure.COMMAND,
                FailureDetail(PROGRAM, reason=str(exc), cause=exc),
            ) from exc

    def _run_bytes(
        self, source: pathlib.Path, output_arguments: tuple[str, ...]
    ) -> BytesCommandOutcome:
        """Run one byte-exact extraction."""
        try:
            return self._runner.run_bytes(self._request(source, output_arguments))
        except CommandError as exc:
            raise AudioExtractionError(
                MediaFailure.COMMAND,
                FailureDetail(PROGRAM, reason=str(exc), cause=exc),
            ) from exc


def _require_success(
    outcome: CommandOutcome | BytesCommandOutcome, source: pathlib.Path
) -> None:
    """Raise an extraction error unless the command exited cleanly.

    A byte outcome is projected to its text counterpart first, so the error
    carries a consistent diagnostic type whichever route produced it.
    """
    if outcome.succeeded:
        return
    text_outcome = (
        _as_text_outcome(outcome)
        if isinstance(outcome, BytesCommandOutcome)
        else outcome
    )
    raise AudioExtractionError(
        MediaFailure.EXIT_NON_ZERO,
        FailureDetail(PROGRAM, source=source, outcome=text_outcome),
    )


def _as_text_outcome(outcome: BytesCommandOutcome) -> CommandOutcome:
    """Project a byte outcome to a text outcome for diagnostics."""
    return CommandOutcome(
        program=outcome.program,
        argv=outcome.argv,
        cwd=outcome.cwd,
        environment_keys=outcome.environment_keys,
        timeout_seconds=outcome.timeout_seconds,
        exit_code=outcome.exit_code,
        stdout=outcome.stdout.decode("utf-8", errors="replace"),
        stderr=outcome.stderr.decode("utf-8", errors="replace"),
        duration_seconds=outcome.duration_seconds,
        resolved_path=outcome.resolved_path,
    )
