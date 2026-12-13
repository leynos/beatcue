#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = ["cuprum==0.2.0b3"]
# ///
"""Measure Cuprum against a plain-subprocess reference implementation.

This harness exists so the adoption postmortem can state what Cuprum costs and
delivers relative to the obvious alternative, rather than asserting it. It runs
the same workloads twice: once through Cuprum's catalogue, deadline and capture
machinery, and once through a small `subprocess` reference that does the
equivalent work with `subprocess.run(..., timeout=..., capture_output=True)`.

Workloads
---------
1. ``probe``   -- short `ffprobe -of json` invocations (startup latency).
2. ``audio``   -- `ffmpeg` audio extraction to normalized mono, delivered
                  through a pipe and through a file.
3. ``cancel``  -- a long extraction cancelled at a fixed wall-clock deadline
                  (teardown latency).

The reference is intentionally tiny and independent: it shares no code with the
BeatCue adapter, so the comparison is not the adapter grading itself.

Run it as a script (the PEP 723 block installs Cuprum into an ephemeral
environment), or from a virtualenv that already has Cuprum 0.2.0b3:

    uv run --script scripts/bench_cuprum.py --source /path/to/clip.mp4

The clip must exist beforehand; ``scripts/make_reference_clip.sh`` generates
the one the postmortem used.
"""

from __future__ import annotations

import json
import resource
import shutil
import statistics
import subprocess  # ruff: ignore[suspicious-subprocess-import] - reference baseline, fixed argv
import sys
import tempfile
import time
import typing as typ
from pathlib import Path

from cuprum import (
    Program,
    ProgramCatalogue,
    RunOutputOptions,
    SafeCmd,
    StdinInput,
    TimeoutExpired,
    sh,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROBE_TIMEOUT = 30.0
AUDIO_TIMEOUT = 300.0
CANCEL_DEADLINE = 1.0
DEFAULT_REPETITIONS = 20
S16LE_BYTES_PER_SAMPLE = 2
ARGV_WITH_VALUE_LENGTH = 3

FFPROBE = shutil.which("ffprobe") or "ffprobe"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"

EXTRACTION_ARGUMENTS: tuple[str, ...] = (
    "-nostdin",
    "-v",
    "error",
    "-y",
    "-i",
    "",
    "-vn",
    "-ac",
    "1",
    "-ar",
    "16000",
)


def _require_success(label: str, *, ok: bool, detail: str) -> None:
    """Abort the benchmark when a workload run did not succeed."""
    if ok:
        return
    print(f"{label} failed: {detail}", file=sys.stderr)
    raise SystemExit(1)


def _catalogue(*programs: str) -> ProgramCatalogue:
    """Return a catalogue for the named programs."""
    return ProgramCatalogue.from_programs(
        *(Program(name) for name in programs), name="bench"
    )


def _extract_arguments(source: Path, destination: str) -> list[str]:
    """Return the shared normalized-mono extraction arguments."""
    arguments = list(EXTRACTION_ARGUMENTS)
    arguments[arguments.index("-i") + 1] = str(source)
    arguments.extend(["-f", "wav", destination])
    return arguments


def _cuprum_probe(catalogue: ProgramCatalogue, source: Path) -> float:
    """Time one Cuprum `ffprobe` invocation."""
    command = sh.make(Program("ffprobe"), catalogue=catalogue)(
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(source),
    )
    started = time.perf_counter()
    result = command.run_sync(timeout=PROBE_TIMEOUT)
    elapsed = time.perf_counter() - started
    _require_success("probe/cuprum", ok=result.ok, detail=result.stderr)
    return elapsed


def _reference_probe(source: Path) -> float:
    """Time one plain-subprocess `ffprobe` invocation."""
    started = time.perf_counter()
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
        [
            FFPROBE,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(source),
        ],
        capture_output=True,
        text=True,
        timeout=PROBE_TIMEOUT,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    elapsed = time.perf_counter() - started
    _require_success(
        "probe/subprocess", ok=result.returncode == 0, detail=result.stderr
    )
    return elapsed


def _cuprum_audio(
    catalogue: ProgramCatalogue, source: Path, destination: Path
) -> float:
    """Time one Cuprum file-backed extraction."""
    command = sh.make(Program("ffmpeg"), catalogue=catalogue)(
        *_extract_arguments(source, str(destination))
    )
    started = time.perf_counter()
    result = command.run_sync(timeout=AUDIO_TIMEOUT)
    elapsed = time.perf_counter() - started
    _require_success("audio-file/cuprum", ok=result.ok, detail=result.stderr)
    return elapsed


def _reference_audio(source: Path, destination: Path) -> float:
    """Time one plain-subprocess file-backed extraction."""
    started = time.perf_counter()
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
        [FFMPEG, *_extract_arguments(source, str(destination))],
        capture_output=True,
        text=True,
        timeout=AUDIO_TIMEOUT,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    elapsed = time.perf_counter() - started
    _require_success(
        "audio-file/subprocess", ok=result.returncode == 0, detail=result.stderr
    )
    return elapsed


def _cuprum_audio_pipe(catalogue: ProgramCatalogue, source: Path) -> tuple[float, int]:
    """Time one Cuprum piped extraction, returning elapsed time and byte count."""
    command = sh.make(Program("ffmpeg"), catalogue=catalogue)(
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "-",
    )
    started = time.perf_counter()
    result = command.run_bytes_sync(timeout=AUDIO_TIMEOUT)
    elapsed = time.perf_counter() - started
    payload = result.stdout or b""
    _require_success(
        "audio-pipe/cuprum",
        ok=result.ok,
        detail=(result.stderr or b"").decode("utf-8", "replace"),
    )
    return elapsed, len(payload)


def _cancel_arguments(source: Path) -> list[str]:
    """Return the long extraction arguments a cancellation interrupts."""
    return [
        "-nostdin",
        "-v",
        "error",
        "-re",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "null",
        "-",
    ]


# A workload large enough that the child would block on a full pipe if the
# parent did not drain it, so a difference between the fast and slow consumers
# is evidence of backpressure rather than of a small payload.
BACKPRESSURE_LINES = 20_000
LINE_DELAY_S = 0.0005


def _child_writes_lines(catalogue: ProgramCatalogue) -> SafeCmd:
    """Return a command that writes many numbered lines as fast as it can."""
    return sh.make(Program("python"), catalogue=catalogue)(
        "-c",
        f"import sys\nfor n in range({BACKPRESSURE_LINES}): print(n, flush=True)",
    )


def _timed_run(command: SafeCmd, on_line: cabc.Callable[[object], None]) -> float:
    """Run ``command`` with a line observer and return its wall-clock seconds."""
    started = time.perf_counter()
    result = command.run_sync(
        timeout=AUDIO_TIMEOUT,
        output=RunOutputOptions(capture=True, on_line=on_line),
        stdin=StdinInput(text=""),
    )
    elapsed = time.perf_counter() - started
    _require_success("backpressure/cuprum", ok=result.ok, detail=result.stderr or "")
    return elapsed


def _cuprum_stream_backpressure(catalogue: ProgramCatalogue) -> dict[str, object]:
    """Measure whether a slow consumer throttles a chatty child.

    The same child writes ``BACKPRESSURE_LINES`` lines in two runs: once with a
    consumer that does nothing, and once with a consumer that sleeps
    ``LINE_DELAY_S`` per line. If the child is throttled rather than buffered,
    the slow run takes materially longer than the fast one, proportional to the
    per-line delay. A buffered implementation would show both runs finishing in
    about the child's own write time. Reporting both timings, and their ratio,
    makes the conclusion reproducible without trusting a single number.
    """
    seen_fast = 0
    seen_slow = 0

    def _fast(line: object) -> None:
        """Count lines without delaying the child."""
        nonlocal seen_fast
        seen_fast += 1

    def _slow(line: object) -> None:
        """Delay each line so the consumer, not the child, sets the pace."""
        nonlocal seen_slow
        seen_slow += 1
        time.sleep(LINE_DELAY_S)

    fast_s = _timed_run(_child_writes_lines(catalogue), _fast)
    slow_s = _timed_run(_child_writes_lines(catalogue), _slow)
    return {
        "lines": BACKPRESSURE_LINES,
        "line_delay_ms": LINE_DELAY_S * 1000,
        "fast_consumer_s": round(fast_s, 3),
        "slow_consumer_s": round(slow_s, 3),
        "slow_over_fast": round(slow_s / fast_s, 2) if fast_s else None,
        "throttled": slow_s > fast_s * 2,
        "fast_lines_seen": seen_fast,
        "slow_lines_seen": seen_slow,
    }


def _cuprum_cancel(catalogue: ProgramCatalogue, source: Path) -> tuple[float, bool]:
    """Time Cuprum's timeout teardown for a long extraction."""
    command = sh.make(Program("ffmpeg"), catalogue=catalogue)(
        *_cancel_arguments(source)
    )
    started = time.perf_counter()
    timed_out = False
    try:
        command.run_sync(timeout=CANCEL_DEADLINE, stdin=StdinInput(text=""))
    except TimeoutExpired:
        timed_out = True
    return time.perf_counter() - started, timed_out


def _reference_cancel(source: Path) -> tuple[float, bool]:
    """Time plain-subprocess timeout teardown for a long extraction."""
    started = time.perf_counter()
    timed_out = False
    try:
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
            [FFMPEG, *_cancel_arguments(source)],
            capture_output=True,
            text=True,
            timeout=CANCEL_DEADLINE,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        timed_out = True
    return time.perf_counter() - started, timed_out


def _summary(label: str, samples: cabc.Sequence[float]) -> dict[str, object]:
    """Return the summary statistics, and the raw samples, for one workload.

    Raw per-run milliseconds are included so a reader can judge the
    distribution and reproduce the aggregates rather than trusting them.
    """
    return {
        "workload": label,
        "runs": len(samples),
        "mean_ms": round(statistics.mean(samples) * 1000, 2),
        "p50_ms": round(statistics.median(samples) * 1000, 2),
        "min_ms": round(min(samples) * 1000, 2),
        "max_ms": round(max(samples) * 1000, 2),
        "stdev_ms": (
            round(statistics.stdev(samples) * 1000, 2) if len(samples) > 1 else 0.0
        ),
        "samples_ms": [round(sample * 1000, 2) for sample in samples],
    }


def _peak_rss_mib() -> float:
    """Return the peak resident set size of this process, in MiB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def _emit(summary: dict[str, object]) -> None:
    """Print one summary as a JSON line."""
    print(json.dumps(summary))


def _parse(argv: cabc.Sequence[str]) -> tuple[Path, int]:
    """Return the source path and repetition count from the command line."""
    positional = argv[1:]
    if not positional or positional[0] in {"-h", "--help"}:
        print(__doc__)
        raise SystemExit(1 if positional else 2)
    if len(positional) > 1:
        return Path(positional[0]), int(positional[1])
    return Path(positional[0]), DEFAULT_REPETITIONS


def _report_probe(catalogue: ProgramCatalogue, source: Path, runs: int) -> None:
    """Measure and report the probe workload."""
    _emit(
        _summary(
            "probe/cuprum", [_cuprum_probe(catalogue, source) for _ in range(runs)]
        )
    )
    _emit(_summary("probe/subprocess", [_reference_probe(source) for _ in range(runs)]))


def _report_audio(catalogue: ProgramCatalogue, source: Path, runs: int) -> None:
    """Measure and report the file-backed and piped audio workloads."""
    with tempfile.TemporaryDirectory() as directory:
        destination = Path(directory) / "audio.wav"
        _emit(
            _summary(
                "audio-file/cuprum",
                [_cuprum_audio(catalogue, source, destination) for _ in range(runs)],
            )
        )
        _emit(
            _summary(
                "audio-file/subprocess",
                [_reference_audio(source, destination) for _ in range(runs)],
            )
        )
    rss_before_pipe = _peak_rss_mib()
    pipe_runs = [_cuprum_audio_pipe(catalogue, source) for _ in range(runs)]
    _emit({
        **_summary("audio-pipe/cuprum", [run[0] for run in pipe_runs]),
        "payload_bytes": pipe_runs[0][1],
        "peak_rss_before_mib": round(rss_before_pipe, 1),
        "peak_rss_after_mib": round(_peak_rss_mib(), 1),
    })


def _report_cancel(catalogue: ProgramCatalogue, source: Path, runs: int) -> None:
    """Measure and report the cancellation workload."""
    cuprum_cancels = [_cuprum_cancel(catalogue, source) for _ in range(runs)]
    reference_cancels = [_reference_cancel(source) for _ in range(runs)]
    _emit({
        "workload": "cancel",
        "cuprum_mean_s": round(statistics.mean(c[0] for c in cuprum_cancels), 3),
        "cuprum_timeouts": sum(1 for c in cuprum_cancels if c[1]),
        "cuprum_samples_s": [round(c[0], 3) for c in cuprum_cancels],
        "subprocess_mean_s": round(statistics.mean(c[0] for c in reference_cancels), 3),
        "subprocess_timeouts": sum(1 for c in reference_cancels if c[1]),
        "subprocess_samples_s": [round(c[0], 3) for c in reference_cancels],
        "runs": runs,
    })


def _report_backpressure() -> None:
    """Measure and report the slow-consumer backpressure workload."""
    _emit({
        "workload": "backpressure/cuprum",
        **_cuprum_stream_backpressure(_catalogue("python")),
    })


def main(argv: cabc.Sequence[str]) -> None:
    """Run every workload and print one JSON line per summary."""
    source, repetitions = _parse(argv)
    if not source.is_file():
        print(f"source clip not found: {source}", file=sys.stderr)
        raise SystemExit(2)
    catalogue = _catalogue("ffprobe", "ffmpeg")
    _emit({
        "metadata": {
            "source": str(source),
            "source_bytes": source.stat().st_size,
            "repetitions": repetitions,
            "python": sys.version,
            "s16le_bytes_per_sample": S16LE_BYTES_PER_SAMPLE,
        }
    })
    _report_probe(catalogue, source, repetitions)
    _report_audio(catalogue, source, repetitions)
    _emit({"peak_rss_mib": round(_peak_rss_mib(), 1)})
    _report_cancel(catalogue, source, repetitions)
    _report_backpressure()


if __name__ == "__main__":
    main(sys.argv)
