"""Run deliberate defects against the baseline and upgraded suites.

Each worktree first runs every selected test unmodified as a control. Each
mutant then changes one line in a scratch copy of the worktree and runs the
same focused test. A test that fails during execution or verification while
the control passed records `detected: true`; a collection or setup error, or a
control failure, is recorded as `inconclusive`. The script emits one JSON line
per control and per case.

Usage::

    python docs/validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/mutation_checks.py \
        <baseline-worktree> <candidate-worktree>
"""

from __future__ import annotations

import dataclasses as dc
import json
import os
import pathlib
import re
import sys
import tempfile
from itertools import starmap

from cuprum import (
    CapturedResult,
    ExecutionContext,
    Program,
    ProgramCatalogue,
    StdinInput,
    scoped,
    sh,
)

ANSI_PATTERN = re.compile(r"\x1b\[[0-9;]*m")
SUMMARY_PATTERN = re.compile(
    r"(\d+) (passed|failed|error|errors|skipped|xfailed|xpassed)"
)
CONTROL_TEST_COUNT = 1
COMMAND_TIMEOUT = 300.0
COMMAND_CATALOGUE = ProgramCatalogue.from_programs(
    Program("rsync"), Program("python"), name="validation"
)


@dc.dataclass(frozen=True, slots=True)
class Mutant:
    """One deliberate defect and the focused test that should notice it."""

    name: str
    path: str
    old: str
    new: str
    test: str


CASES = [
    (
        "argv_dropped",
        "beatcue/adapters/outbound/commands_cuprum.py",
        "request.argv",
        'request.argv[:0] + ("--bogus",) + request.argv[1:]',
        "tests/test_commands_cuprum.py::test_run_verifies_the_exact_argument_vector",
    ),
    (
        "environment_overlay_dropped",
        "beatcue/adapters/outbound/commands_cuprum.py",
        "env=dict(request.environment or {}),",
        "env={},",
        "tests/test_commands_cuprum.py::test_run_records_environment_keys_without_values",
    ),
    (
        "stdin_dropped",
        "beatcue/adapters/outbound/commands_cuprum.py",
        'stdin=StdinInput(text=request.stdin_text or ""),',
        'stdin=StdinInput(text=""),',
        "tests/test_commands_cuprum.py::test_run_passes_standard_input_to_the_child",
    ),
    (
        "exit_code_forced_zero",
        "beatcue/adapters/outbound/commands_cuprum.py",
        "exit_code=result.exit_code,",
        "exit_code=0,",
        "tests/test_commands_cuprum.py::test_run_reports_a_non_zero_exit_as_an_outcome",
    ),
    (
        "ffprobe_vector_changed",
        "beatcue/adapters/outbound/media_ffprobe.py",
        '"-print_format",\n            "json",',
        '"-print_format",\n            "default",',
        "tests/test_media_ffprobe.py::test_probe_parses_json_from_stdout",
    ),
    (
        "ffprobe_parses_stderr",
        "beatcue/adapters/outbound/media_ffprobe.py",
        "json.loads(outcome.stdout)",
        "json.loads(outcome.stdout + outcome.stderr)",
        "tests/test_media_ffprobe.py::test_probe_ignores_stderr_text",
    ),
    (
        "ffmpeg_vector_changed",
        "beatcue/adapters/outbound/media_ffmpeg_audio.py",
        '"-f", "wav", temporary_path',
        '"-f", "s16le", temporary_path',
        "tests/test_media_ffmpeg_audio.py::test_extract_to_file_writes_atomically_to_a_temporary_path",
    ),
    (
        "expectation_vector_changed",
        "tests/test_commands_cuprum.py",
        '"-show_format", "clip.mp4"',
        '"-show_streams", "clip.mp4"',
        "tests/test_commands_cuprum.py::test_run_verifies_the_exact_argument_vector",
    ),
    (
        "double_name_changed",
        "tests/test_media_ffprobe.py",
        'cmd_mox.mock("ffprobe").returns(',
        'cmd_mox.mock("ffprobe-other").returns(',
        "tests/test_media_ffprobe.py::test_probe_ignores_stderr_text",
    ),
]


def _parse_summary(output: str) -> dict[str, int]:
    """Return counts from pytest's final summary line."""
    plain = ANSI_PATTERN.sub("", output)
    summary_lines = [
        line
        for line in plain.splitlines()
        if SUMMARY_PATTERN.search(line) and " in " in line
    ]
    if not summary_lines:
        return {}
    counts: dict[str, int] = {}
    for count, kind in SUMMARY_PATTERN.findall(summary_lines[-1]):
        key = "error" if kind == "errors" else kind
        counts[key] = counts.get(key, 0) + int(count)
    return counts


def _command(
    program: str,
    *argv: str,
    cwd: pathlib.Path | None = None,
    env_path: str | None = None,
) -> CapturedResult:
    """Build a catalogued command under an optional working directory and PATH."""
    env = {"PATH": env_path} if env_path is not None else None
    context = ExecutionContext(cwd=cwd, env=env)
    with scoped(catalogue=COMMAND_CATALOGUE):
        command = sh.make(Program(program), catalogue=COMMAND_CATALOGUE)(*argv)
        return command.run_sync(
            timeout=COMMAND_TIMEOUT,
            context=context,
            stdin=StdinInput(text=""),
        )


def _run_pytest(
    src: pathlib.Path, workdir: pathlib.Path, test: str
) -> dict[str, object]:
    """Run one test in *workdir* with the worktree's virtualenv."""
    env_path = f"{src / '.venv' / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"
    result = _command(
        "python",
        "-m",
        "pytest",
        "-q",
        test,
        cwd=workdir,
        env_path=env_path,
    )
    output = (result.stdout or "") + (result.stderr or "")
    return {
        "returncode": result.exit_code,
        "summary": _parse_summary(output),
        "tail": "\n".join(output.splitlines()[-8:]),
    }


def _copy_worktree(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Copy *src* to *dst* without virtualenv or cache directories."""
    try:
        result = _command(
            "rsync",
            "-a",
            "--exclude",
            ".venv",
            "--exclude",
            ".git",
            "--exclude",
            ".pytest_cache",
            "--exclude",
            ".ruff_cache",
            f"{src}/",
            f"{dst}/",
        )
    except FileNotFoundError as exc:
        msg = "rsync is required on PATH to copy the worktree"
        raise SystemExit(msg) from exc
    if not result.ok:
        msg = f"rsync failed: {result.stderr}"
        raise SystemExit(msg)


def _control_passes(result: dict[str, object]) -> bool:
    """Return whether an unmodified run passed exactly one test."""
    summary = result["summary"]
    return (
        result["returncode"] == 0
        and isinstance(summary, dict)
        and summary.get("passed") == CONTROL_TEST_COUNT
    )


def _run_case(
    src: pathlib.Path, label: str, mutant: Mutant, control: dict[str, object]
) -> dict[str, object]:
    """Apply one mutant to a scratch copy and run its focused test."""
    with tempfile.TemporaryDirectory(prefix="beatcue-mut-") as scratch:
        dst = pathlib.Path(scratch)
        _copy_worktree(src, dst)
        target = dst / mutant.path
        content = target.read_text()
        if mutant.old not in content:
            msg = f"mutant {mutant.name} does not apply to {mutant.path}"
            raise SystemExit(msg)
        target.write_text(content.replace(mutant.old, mutant.new, 1))
        result = _run_pytest(src, dst, mutant.test)
    summary = result["summary"]
    control_passed = control["passed"]
    outcome = _classify(result, control_passed=control_passed)
    return {
        "label": label,
        "mutant": mutant.name,
        "test": mutant.test,
        "returncode": result["returncode"],
        "summary": summary,
        "control_passed": control_passed,
        "detected": outcome == "detected",
        "outcome": outcome,
        "tail": result["tail"],
    }


def _classify(result: dict[str, object], *, control_passed: bool) -> str:
    """Classify a mutant run given whether its unmodified control passed."""
    summary = result["summary"]
    has_summary = isinstance(summary, dict) and bool(summary)
    if not (control_passed and has_summary):
        return "inconclusive"
    if result["returncode"] == 0:
        return "not_detected"
    # A test failure is detection. A setup or teardown error is detection only
    # when pytest also reports the test itself reached execution, because a
    # collection failure would otherwise be mistaken for a noticed mutation.
    if summary.get("failed", 0) > 0:
        return "detected"
    if summary.get("passed", 0) > 0 and summary.get("error", 0) > 0:
        return "detected" if result["returncode"] == 1 else "inconclusive"
    return "inconclusive"


def main(argv: list[str]) -> None:
    """Run the unmodified controls, then every mutant against both worktrees."""
    baseline = pathlib.Path(argv[1]).resolve()
    candidate = pathlib.Path(argv[2]).resolve()
    cases = list(starmap(Mutant, CASES))
    for label, root in (("0.2", baseline), ("0.3", candidate)):
        controls: dict[str, dict[str, object]] = {}
        for test in dict.fromkeys(case.test for case in cases):
            result = _run_pytest(root, root, test)
            passed = _control_passes(result)
            controls[test] = {"passed": passed}
            print(
                json.dumps({
                    "label": label,
                    "control": True,
                    "test": test,
                    "returncode": result["returncode"],
                    "summary": result["summary"],
                    "passed": passed,
                })
            )
        for case in cases:
            record = _run_case(root, label, case, controls[case.test])
            print(json.dumps(record))


if __name__ == "__main__":
    main(sys.argv)
