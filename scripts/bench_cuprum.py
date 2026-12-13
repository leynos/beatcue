#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = ["cuprum==0.2.0b3"]
# ///
"""Measure Cuprum against a plain-subprocess reference implementation.

This harness exists so the adoption postmortem can state what Cuprum costs and
delivers relative to the obvious alternative, rather than asserting it. It runs
the same three workloads twice: once through Cuprum's catalogue, deadline and
capture machinery, and once through a small `subprocess` reference that does
the equivalent work with `subprocess.run(..., timeout=..., capture_output=True)`.

Workloads
---------
1. ``probe``   -- short `ffprobe -of json` invocations (startup latency).
2. ``audio``   -- `ffmpeg` audio extraction to normalized mono, delivered
                  through a pipe and through a file.
3. ``cancel``  -- a long extraction cancelled at a fixed wall-clock deadline
                  (teardown latency and residual processes).

The reference is intentionally tiny and independent: it shares no code with
the BeatCue adapter, so the comparison is not the adapter grading itself.

Run it as a script (the PEP 723 block installs Cuprum into an ephemeral
environment), or from a virtualenv that already has Cuprum 0.2.0b3:

    uv run --script scripts/bench_cuprum.py --source /path/to/clip.mp4

The clip must exist beforehand. ``scripts/bench_cuprum.py --help`` lists every
option.
"""

from __future__ import annotations

import json
import resource
import statistics
import subprocess
import sys
import time
import typing as typ
from pathlib import Path

from cuprum import Program, ProgramCatalogue, StdinInput, sh

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROBE_TIMEOUT = 30.0
AUDIO_TIMEOUT = 300.0
CANCEL_DEADLINE = 1.0


def _catalogue(*programs: str) -> ProgramCatalogue:
    """Return a catalogue for the named programs."""
    return ProgramCatalogue.from_programs(
        *(Program(name) for name in programs), name="bench"
    )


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
    assert result.ok, result.stderr
    return elapsed


def _reference_probe(source: Path) -> float:
    """Time one plain-subprocess `ffprobe` invocation."""
    started = time.perf_counter()
    result = subprocess.run(
        [
            "ffprobe",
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
    assert result.returncode == 0, result.stderr
    return elapsed


def _extract_arguments(source: Path, destination: str) -> list[str]:
    """Return the shared normalized-mono extraction arguments."""
    return [
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "wav",
        destination,
    ]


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
    assert result.ok, result.stderr
    return elapsed


def _reference_audio(source: Path, destination: Path) -> float:
    """Time one plain-subprocess file-backed extraction."""
    started = time.perf_counter()
    result = subprocess.run(
        ["ffmpeg", *_extract_arguments(source, str(destination))],
        capture_output=True,
        text=True,
        timeout=AUDIO_TIMEOUT,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    elapsed = time.perf_counter() - started
    assert result.returncode == 0, result.stderr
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
    assert result.ok, result.stderr
    return elapsed, len(result.stdout or b"")


def _cuprum_cancel(catalogue: ProgramCatalogue, source: Path) -> tuple[float, bool]:
    """Time Cuprum's timeout teardown for a long extraction."""
    command = sh.make(Program("ffmpeg"), catalogue=catalogue)(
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
    )
    started = time.perf_counter()
    timed_out = False
    try:
        command.run_sync(timeout=CANCEL_DEADLINE, stdin=StdinInput(text=""))
    except Exception:  # noqa: BLE001 - the deadline is the outcome under test
        timed_out = True
    return time.perf_counter() - started, timed_out


def _reference_cancel(source: Path) -> tuple[float, bool]:
    """Time plain-subprocess timeout teardown for a long extraction."""
    started = time.perf_counter()
    timed_out = False
    try:
        subprocess.run(
            [
                "ffmpeg",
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
            ],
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
    """Return the summary statistics for one labelled sample set."""
    return {
        "workload": label,
        "runs": len(samples),
        "mean_ms": round(statistics.mean(samples) * 1000, 2),
        "p50_ms": round(statistics.median(samples) * 1000, 2),
        "min_ms": round(min(samples) * 1000, 2),
        "max_ms": round(max(samples) * 1000, 2),
        "stdev_ms": round(statistics.stdev(samples) * 1000, 2)
        if len(samples) > 1
        else 0.0,
    }


def _peak_rss_mib() -> float:
    """Return the peak resident set size of this process, in MiB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def _parse(argv: cabc.Sequence[str]) -> tuple[Path, int]:
    """Return the source path and repetition count from the command line."""
    if len(argv) < 2 or argv[1] in {"-h", "--help"}:
        print(__doc__)
        raise SystemExit(0 if len(argv) >= 2 else 2)
    source = Path(argv[1])
    repetitions = int(argv[2]) if len(argv) > 2 else 20
    return source, repetitions


def main(argv: cabc.Sequence[str]) -> None:
    """Run every workload and print one JSON line per summary."""
    source, repetitions = _parse(argv)
    if not source.is_file():
        print(f"source clip not found: {source}", file=sys.stderr)
        raise SystemExit(2)
    catalogue = _catalogue("ffprobe", "ffmpeg")

    print(
        json.dumps({
            "metadata": {
                "source": str(source),
                "source_bytes": source.stat().st_size,
                "repetitions": repetitions,
                "python": sys.version,
            }
        })
    )

    cuprum_probes = [_cuprum_probe(catalogue, source) for _ in range(repetitions)]
    reference_probes = [_reference_probe(source) for _ in range(repetitions)]
    print(json.dumps(_summary("probe/cuprum", cuprum_probes)))
    print(json.dumps(_summary("probe/subprocess", reference_probes)))

    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        destination = Path(directory) / "audio.wav"
        cuprum_audio = [
            _cuprum_audio(catalogue, source, destination) for _ in range(repetitions)
        ]
        reference_audio = [
            _reference_audio(source, destination) for _ in range(repetitions)
        ]
    print(json.dumps(_summary("audio-file/cuprum", cuprum_audio)))
    print(json.dumps(_summary("audio-file/subprocess", reference_audio)))

    rss_before_pipe = _peak_rss_mib()
    pipe_runs = [_cuprum_audio_pipe(catalogue, source) for _ in range(repetitions)]
    print(
        json.dumps({
            **_summary("audio-pipe/cuprum", [run[0] for run in pipe_runs]),
            "payload_bytes": pipe_runs[0][1],
            "peak_rss_before_mib": round(rss_before_pipe, 1),
            "peak_rss_after_mib": round(_peak_rss_mib(), 1),
        })
    )
    print(json.dumps({"peak_rss_mib": round(_peak_rss_mib(), 1)}))

    cuprum_cancels = [_cuprum_cancel(catalogue, source) for _ in range(repetitions)]
    reference_cancels = [_reference_cancel(source) for _ in range(repetitions)]
    print(
        json.dumps({
            "workload": "cancel",
            "cuprum_mean_s": round(statistics.mean(c[0] for c in cuprum_cancels), 3),
            "cuprum_timeouts": sum(1 for c in cuprum_cancels if c[1]),
            "subprocess_mean_s": round(
                statistics.mean(c[0] for c in reference_cancels), 3
            ),
            "subprocess_timeouts": sum(1 for c in reference_cancels if c[1]),
            "runs": repetitions,
        })
    )


if __name__ == "__main__":
    main(sys.argv)
