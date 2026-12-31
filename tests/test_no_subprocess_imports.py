"""Static contract: production code never bypasses the command runner."""

from __future__ import annotations

import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BEATCUE_ROOT = PROJECT_ROOT / "beatcue"
FORBIDDEN_MODULES = {"subprocess", "pty"}
FORBIDDEN_OS_CALLS = {"system", "popen"}
FORBIDDEN_OS_PREFIXES = ("spawn", "exec")
FORBIDDEN_ASYNCIO_CALLS = {"create_subprocess_exec", "create_subprocess_shell"}


def _is_forbidden_os_call(attribute: str) -> bool:
    """Return whether an ``os`` attribute spawns a process."""
    return attribute in FORBIDDEN_OS_CALLS or attribute.startswith(
        FORBIDDEN_OS_PREFIXES
    )


def _matches_call(node: ast.Call) -> str | None:
    """Return the forbidden form name when a call matches the contract."""
    func = node.func
    if not isinstance(func, ast.Attribute) or not isinstance(func.value, ast.Name):
        return None
    owner, attribute = func.value.id, func.attr
    if owner == "os" and _is_forbidden_os_call(attribute):
        return f"os.{attribute}"
    if owner == "asyncio" and attribute in FORBIDDEN_ASYNCIO_CALLS:
        return f"asyncio.{attribute}"
    return None


def _is_forbidden_module(name: str | None) -> bool:
    """Return whether an import name resolves to a forbidden module."""
    return name is not None and name.split(".")[0] in FORBIDDEN_MODULES


def _imported_names(tree: ast.AST) -> set[str]:
    """Return every module name imported by an AST."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            names.add(node.module)
    return names


def _module_imports(tree: ast.AST) -> set[str]:
    """Return forbidden modules imported by an AST."""
    return {name for name in _imported_names(tree) if _is_forbidden_module(name)}


def scan_source(source: str) -> list[str]:
    """Return every forbidden import or call found in ``source``.

    Examples
    --------
    >>> scan_source("import subprocess")
    ['import: subprocess']
    """
    tree = ast.parse(source)
    findings = [f"import: {name}" for name in sorted(_module_imports(tree))]
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            matched = _matches_call(node)
            if matched is not None:
                findings.append(f"call: {matched}")
    return findings


def test_production_package_has_no_forbidden_subprocess_usage() -> None:
    """Every production module delegates external commands to the runner."""
    offenses = {
        str(path.relative_to(PROJECT_ROOT)): findings
        for path in sorted(BEATCUE_ROOT.rglob("*.py"))
        if (findings := scan_source(path.read_text(encoding="utf-8")))
    }

    assert not offenses, f"forbidden subprocess usage: {offenses}"


def test_scanner_detects_each_forbidden_form() -> None:
    """The scanner itself is mutation-checked against each forbidden spelling."""
    cases = [
        "import subprocess",
        "from subprocess import run",
        "import pty",
        "import os\nos.system('true')",
        "import os\nos.popen('true')",
        "import os\nos.spawnv(0, 'true', [])",
        "import os\nos.execvp('true', [])",
        "import asyncio\nasyncio.create_subprocess_exec()",
        "import asyncio\nasyncio.create_subprocess_shell()",
    ]
    for source in cases:
        assert scan_source(source), f"scanner missed: {source!r}"


def test_scanner_allows_safe_os_usage() -> None:
    """Unrelated os functions are not flagged."""
    assert scan_source("import os\nos.close(1)") == []
