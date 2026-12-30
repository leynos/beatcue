"""Measure CmdMox controller and shim overhead across CmdMox versions.

Run the same script in an environment with cmd-mox 0.2.0 and one with
cmd-mox 0.3.0b1. It uses only the public CmdMox API so the same harness runs
against both releases.

Workloads
---------
1. ``lifecycle`` -- controller enter, register a stub, replay, verify and exit.
2. ``shim``      -- one mocked command invocation through a PATH shim.
3. ``error``     -- one mocked command invocation whose exit status is non-zero.
4. ``cycle``     -- one full controller lifecycle that includes one shimmed
                    invocation, measuring startup, invocation and teardown.
5. ``suite``     -- pytest wall-clock time for the full suite and the CmdMox
                    test modules, serial and under pytest-xdist.

Put the virtualenv's ``bin`` directory first on ``PATH``: a shim's shebang
resolves ``python3`` through ``PATH``, and Python 3.12 cannot import CmdMox's
shim (upstream issue #425).
"""

from __future__ import annotations

import json
import resource
import shutil
import sys
import time
from importlib import metadata
from pathlib import Path

from cmd_mox import CmdMox
from cuprum import (
    ExecutionContext,
    Program,
    ProgramCatalogue,
    StdinInput,
    scoped,
    sh,
)

DEFAULT_ROUNDS = 5
ACCEPTED_EXIT_CODES = 2
EXIT_CODE_OK = 0
LIFECYCLE_SAMPLES = 20
INVOCATION_SAMPLES = 10
SUITE_OPTION = "--suite"


def _catalogue(program: str) -> ProgramCatalogue:
    """Return a one-program catalogue for a benchmarked executable."""
    return ProgramCatalogue.from_programs(Program(program), name="cmd-mox-benchmark")


def _version() -> str:
    """Return the installed cmd-mox distribution version."""
    return metadata.version("cmd-mox")


def _shim_tool() -> str:
    """Return the active PATH shim for the measured command."""
    tool = shutil.which("ffprobe")
    if tool is None:
        msg = "ffprobe shim is required"
        raise SystemExit(msg)
    return tool


def _lifecycle_round(runs: int) -> list[float]:
    """Measure controller lifecycle time per round in milliseconds."""
    samples: list[float] = []
    for _ in range(runs):
        started = time.perf_counter()
        with CmdMox(verify_on_exit=False) as mox:
            mox.stub("ffprobe").returns(stdout="")
            mox.replay()
            mox.verify()
        samples.append((time.perf_counter() - started) * 1000)
    return samples


def _invocation_round(runs: int, *, exit_code: int = EXIT_CODE_OK) -> list[float]:
    """Measure one shimmed command invocation per sample in milliseconds."""
    samples: list[float] = []
    with CmdMox(verify_on_exit=False) as mox:
        mox.stub("ffprobe").returns(stdout="", stderr="", exit_code=exit_code)
        mox.replay()
        tool = _shim_tool()
        catalogue = _catalogue(tool)
        with scoped(catalogue=catalogue):
            command = sh.make(Program(tool), catalogue=catalogue)("-version")
            for _ in range(runs):
                started = time.perf_counter()
                done = command.run_sync(
                    context=ExecutionContext(),
                    stdin=StdinInput(text=""),
                )
                elapsed = (time.perf_counter() - started) * 1000
                if done.exit_code != exit_code:
                    msg = f"shim returned {done.exit_code}, expected {exit_code}"
                    raise SystemExit(msg)
                samples.append(elapsed)
        # Stubs are excluded from call-count verification, so count the
        # shim-captured journal entries to prove every call reached the server.
        if len(mox.journal) != runs:
            msg = f"journal recorded {len(mox.journal)} calls, expected {runs}"
            raise SystemExit(msg)
        mox.verify()
    return samples


def _cycle_round(runs: int) -> list[float]:
    """Measure one lifecycle containing a single shimmed call, in milliseconds."""
    samples: list[float] = []
    for _ in range(runs):
        started = time.perf_counter()
        with CmdMox(verify_on_exit=False) as mox:
            mox.stub("ffprobe").returns(stdout="", stderr="", exit_code=EXIT_CODE_OK)
            mox.replay()
            tool = _shim_tool()
            catalogue = _catalogue(tool)
            with scoped(catalogue=catalogue):
                command = sh.make(Program(tool), catalogue=catalogue)("-version")
                done = command.run_sync(
                    context=ExecutionContext(),
                    stdin=StdinInput(text=""),
                )
            if done.exit_code != EXIT_CODE_OK:
                msg = f"shim failed with status {done.exit_code}"
                raise SystemExit(msg)
            if len(mox.journal) != 1:
                msg = "cycle invocation was not recorded in the journal"
                raise SystemExit(msg)
            mox.verify()
        samples.append((time.perf_counter() - started) * 1000)
    return samples


def _suite(args: tuple[str, ...]) -> dict[str, object]:
    """Run one pytest command and report wall time and peak child RSS."""
    catalogue = _catalogue(sys.executable)
    with scoped(catalogue=catalogue):
        command = sh.make(Program(sys.executable), catalogue=catalogue)(*args)
        started = time.perf_counter()
        done = command.run_sync(
            context=ExecutionContext(cwd=Path.cwd()),
            stdin=StdinInput(text=""),
        )
        elapsed = time.perf_counter() - started
    peak_child_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return {
        "command": [sys.executable, *args],
        "wall_s": round(elapsed, 3),
        "returncode": done.exit_code,
        "peak_child_rss_kib": peak_child_kib,
        "tail": (done.stdout + done.stderr)[-500:],
    }


def _suite_rounds(label: str, round_index: int | None) -> None:
    """Run the full pytest suite serially and under xdist."""
    target_modules = (
        "tests/test_commands_cuprum.py",
        "tests/test_media_ffprobe.py",
        "tests/test_media_ffmpeg_audio.py",
    )
    for name, args in (
        ("target_serial", ("-m", "pytest", "-q", *target_modules)),
        ("target_xdist", ("-m", "pytest", "-q", "-n", "auto", *target_modules)),
        ("full_serial", ("-m", "pytest", "-q")),
        ("full_xdist", ("-m", "pytest", "-q", "-n", "auto")),
    ):
        result = _suite(args)
        record: dict[str, object] = {"label": label, "workload": name}
        if round_index is not None:
            record["round"] = round_index
        result.update(record)
        _emit(result)


def _emit(record: dict[str, object]) -> None:
    """Write one JSON line to standard output."""
    print(json.dumps(record))


def _parse_options(args: list[str]) -> tuple[list[str], bool]:
    """Split the positional arguments from the supported option flags."""
    suite = SUITE_OPTION in args
    positional = [arg for arg in args if arg != SUITE_OPTION]
    return positional, suite


def _parse_positional(positional: list[str]) -> tuple[str, int, int | None]:
    """Return the label, round count and optional single round index."""
    label = positional[0] if positional else _version()
    rounds = int(positional[1]) if len(positional) > 1 else DEFAULT_ROUNDS
    round_index = int(positional[2]) if len(positional) >= 3 else None  # ruff: ignore[magic-value-comparison]
    return label, rounds, round_index


def main(argv: list[str]) -> None:
    """Run every benchmark workload and write JSON Lines to standard output.

    Parameters
    ----------
    argv : list[str]
        Command-line arguments. ``argv[0]`` is the program name. The optional
        positional arguments are the version label (defaults to the installed
        ``cmd-mox`` version), the total round count used for the header, and a
        single round index to run instead of the default range. The
        ``--suite`` option may appear anywhere after the program name and adds
        the pytest suite timings.

    Raises
    ------
    SystemExit
        If a shim invocation does not return the configured status, does not
        reach the journal, or a required shim is missing.
    """
    positional, suite = _parse_options(argv[1:])
    label, rounds, round_index = _parse_positional(positional)
    selected = [round_index] if round_index is not None else list(range(1, rounds + 1))
    _emit({
        "label": label,
        "cmd_mox_version": _version(),
        "python": sys.version,
        "platform": sys.platform,
        "rounds": rounds,
    })
    for round_number in selected:
        _emit({
            "label": label,
            "round": round_number,
            "workload": "lifecycle_ms",
            "samples_ms": _lifecycle_round(LIFECYCLE_SAMPLES),
        })
        _emit({
            "label": label,
            "round": round_number,
            "workload": "shim_ms",
            "samples_ms": _invocation_round(INVOCATION_SAMPLES),
        })
        _emit({
            "label": label,
            "round": round_number,
            "workload": "error_shim_ms",
            "samples_ms": _invocation_round(
                INVOCATION_SAMPLES, exit_code=ACCEPTED_EXIT_CODES
            ),
        })
        _emit({
            "label": label,
            "round": round_number,
            "workload": "cycle_ms",
            "samples_ms": _cycle_round(INVOCATION_SAMPLES),
        })
    if suite:
        for round_number in selected:
            _suite_rounds(label, round_number)


if __name__ == "__main__":
    main(sys.argv)
