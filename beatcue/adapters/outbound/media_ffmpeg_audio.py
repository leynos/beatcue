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

Two behaviours are deliberate:

- **A no-audio input is a diagnostic, not a failure.** `ffmpeg` exits non-zero
  and prints "does not contain any stream" when the input has no audio, so the
  adapter recognises that case and returns an extraction with
  ``has_audio=False``. The application layer can then keep visual analysis
  available and record a diagnostic, as the design requires.
- **A file is written atomically.** The extraction writes to a temporary file
  in the destination directory and renames it into place only after `ffmpeg`
  exits cleanly. A failure, a timeout, or an absent audio stream leaves any
  existing destination untouched and removes the temporary file. `ffmpeg` runs
  with ``-n`` (never overwrite), so the rename is the only step that can
  replace the caller's file.
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import re
import tempfile

from beatcue.domain.command_errors import CommandError
from beatcue.domain.media_errors import (
    AudioExtractionError,
    FailureDetail,
    MediaFailure,
)
from beatcue.domain.ports import (
    AudioExtraction,
    BytesCommandOutcome,
    CommandOutcome,
    CommandRequest,
    CommandRunner,
)

DEFAULT_AUDIO_TIMEOUT_SECONDS = 600.0
PROGRAM = "ffmpeg"
TARGET_SAMPLE_RATE_HZ = 16_000
TARGET_CHANNELS = 1
SAMPLE_FORMAT = "s16le"

# `ffmpeg` reports an input with no audio stream on a line of its own, as
# "[<muxer> @ <addr>] Output file does not contain any stream". Matching the
# whole line, with or without the leading context tag, keeps a *file name* that
# happens to contain the phrase from being mistaken for the diagnostic: a name
# appears in "Error opening output file <name>", which this pattern rejects.
_NO_AUDIO_PATTERN = re.compile(
    r"^(?:\[[^\]]*\]\s*)?Output file .*does not contain any stream\.?$",
    re.MULTILINE,
)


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
        it. A successful extraction replaces ``destination`` atomically; any
        failure leaves an existing ``destination`` untouched.

        Parameters
        ----------
        source:
            The media path to extract from.
        destination:
            Where the WAV file is written.

        Returns
        -------
        AudioExtraction
            A file-backed extraction naming ``destination``, or a diagnostic
            with ``has_audio=False`` when the input carries no audio stream.

        Raises
        ------
        AudioExtractionError
            If `ffmpeg` is missing or fails for a reason other than absent
            audio.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        # A reserved but nonexistent path: `ffmpeg` runs with `-n`, so it must
        # not already exist, and `mkstemp` would create it.
        temporary_path = _reserve_temporary_path(destination)
        try:
            outcome = self._run(source, ("-f", "wav", temporary_path))
            if _is_no_audio(outcome):
                # A partial file can exist even when only audio is missing.
                _discard(temporary_path)
                return _no_audio()
            _require_success(outcome, source)
            pathlib.Path(temporary_path).replace(destination)
        except BaseException:
            _discard(temporary_path)
            raise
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
            A payload-backed extraction carrying the PCM bytes, or a
            diagnostic with ``has_audio=False`` when the input carries no
            audio stream.

        Raises
        ------
        AudioExtractionError
            If `ffmpeg` is missing or fails for a reason other than absent
            audio.
        """
        outcome = self._run_bytes(source, ("-f", SAMPLE_FORMAT, "-"))
        if _is_no_audio(outcome):
            return _no_audio()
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
                "-n",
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


def _reserve_temporary_path(destination: pathlib.Path) -> str:
    """Return a unique, as-yet-nonexistent path beside ``destination``.

    ``mkstemp`` both reserves a unique name and creates the file, but `ffmpeg`
    runs with ``-n`` and needs the path to be free, so the just-created file is
    removed immediately. The name stays reserved for this process.
    """
    descriptor, path = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.stem}-", suffix=".wav"
    )
    os.close(descriptor)
    pathlib.Path(path).unlink()
    return path


def _no_audio() -> AudioExtraction:
    """Return the diagnostic for media that carries no audio stream."""
    return AudioExtraction(
        path=None,
        payload=None,
        sample_rate_hz=TARGET_SAMPLE_RATE_HZ,
        channels=TARGET_CHANNELS,
        sample_format=SAMPLE_FORMAT,
        has_audio=False,
    )


def _is_no_audio(outcome: CommandOutcome | BytesCommandOutcome) -> bool:
    """Return whether a failed run failed only because the input has no audio."""
    if outcome.succeeded:
        return False
    stderr = outcome.stderr
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    return _NO_AUDIO_PATTERN.search(stderr) is not None


def _discard(path: str) -> None:
    """Remove a temporary output file, ignoring an already-absent file."""
    with contextlib.suppress(FileNotFoundError):
        pathlib.Path(path).unlink()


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
