"""Measure CmdMox controller and shim overhead across CmdMox versions.

Run the same script in an environment with cmd-mox 0.2.0 and one with
cmd-mox 0.3.0b1. It uses only the public CmdMox controller API so the same
harness runs against both releases.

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
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv only, no shell
import sys
import time
from importlib import metadata
from pathlib import Path

from cmd_mox import CmdMox

DEFAULT_ROUNDS = 5
ARG_LABEL = 1
ARG_ROUNDS = 2
ARG_ROUND_INDEX = 3


def _version() -> str:
    """Return the installed cmd-mox distribution version."""
    return metadata.version("cmd-mox")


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


def _invocation_round(runs: int, *, exit_code: int = 0) -> list[float]:
    """Measure one shimmed command invocation per sample in milliseconds."""
    samples: list[float] = []
    with CmdMox(verify_on_exit=False) as mox:
        mox.stub("ffprobe").returns(stdout="", stderr="", exit_code=exit_code)
        mox.replay()
        tool = shutil.which("ffprobe")
        if tool is None:
            msg = "ffprobe shim is required"
            raise SystemExit(msg)
        for _ in range(runs):
            started = time.perf_counter()
            subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
                [tool, "-version"],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            samples.append((time.perf_counter() - started) * 1000)
        mox.verify()
    return samples


def _cycle_round(runs: int) -> list[float]:
    """Measure one lifecycle containing a single shimmed call, in milliseconds."""
    samples: list[float] = []
    for _ in range(runs):
        started = time.perf_counter()
        with CmdMox(verify_on_exit=False) as mox:
            mox.stub("ffprobe").returns(stdout="", stderr="", exit_code=0)
            mox.replay()
            tool = shutil.which("ffprobe")
            if tool is None:
                msg = "ffprobe shim is required"
                raise SystemExit(msg)
            done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
                [tool, "-version"],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            if done.returncode != 0:
                msg = f"shim failed with status {done.returncode}"
                raise SystemExit(msg)
            mox.verify()
        samples.append((time.perf_counter() - started) * 1000)
    return samples


def _suite(command: list[str]) -> dict[str, object]:
    """Run one pytest command and report wall time and peak child RSS."""
    started = time.perf_counter()
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
        command,
        cwd=Path.cwd(),
        capture_output=True,
        text=True,
        check=False,
    )
    elapsed = time.perf_counter() - started
    peak_child_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return {
        "command": command,
        "wall_s": round(elapsed, 3),
        "returncode": done.returncode,
        "peak_child_rss_kib": peak_child_kib,
        "tail": (done.stdout + done.stderr)[-500:],
    }


def _suite_rounds(label: str, round_index: int) -> None:
    """Run the full pytest suite serially and under xdist."""
    pytest_cmd = [sys.executable, "-m", "pytest"]
    target_modules = [
        "tests/test_commands_cuprum.py",
        "tests/test_media_ffprobe.py",
        "tests/test_media_ffmpeg_audio.py",
    ]
    for name, command in (
        ("target_serial", [*pytest_cmd, "-q", *target_modules]),
        ("target_xdist", [*pytest_cmd, "-q", "-n", "auto", *target_modules]),
        ("full_serial", [*pytest_cmd, "-q"]),
        ("full_xdist", [*pytest_cmd, "-q", "-n", "auto"]),
    ):
        result = _suite(command)
        result.update({"label": label, "round": round_index, "workload": name})
        _emit(result)


def _emit(record: dict[str, object]) -> None:
    """Write one JSON line to standard output."""
    print(json.dumps(record))


def main(argv: list[str]) -> None:
    """Run every benchmark workload and print JSON lines."""
    label = argv[1] if len(argv) > ARG_LABEL else _version()
    rounds = int(argv[ARG_ROUNDS]) if len(argv) > ARG_ROUNDS else DEFAULT_ROUNDS
    selected = (
        [int(argv[ARG_ROUND_INDEX])]
        if len(argv) > ARG_ROUND_INDEX
        else list(range(1, rounds + 1))
    )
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
            "samples_ms": _lifecycle_round(20),
        })
        _emit({
            "label": label,
            "round": round_number,
            "workload": "shim_ms",
            "samples_ms": _invocation_round(10),
        })
        _emit({
            "label": label,
            "round": round_number,
            "workload": "error_shim_ms",
            "samples_ms": _invocation_round(10, exit_code=2),
        })
        _emit({
            "label": label,
            "round": round_number,
            "workload": "cycle_ms",
            "samples_ms": _cycle_round(10),
        })
    if "--suite" in argv:
        _suite_rounds(label, selected[0])


if __name__ == "__main__":
    main(sys.argv)
