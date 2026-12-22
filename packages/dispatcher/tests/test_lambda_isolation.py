"""The Lambda import path does not load Postgres."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "dispatcher"
LAMBDA_MODULES = (
    "handler.py",
    "dispatch.py",
    "claims.py",
    "fargate.py",
    "plan.py",
    "points.py",
    "schedule_doc.py",
)
FORBIDDEN = (
    "psycopg",
    "db",
    "dispatcher.rds_sync",
    "dispatcher.live_lines",
    "dispatcher.snapshot_task",
)


def test_lambda_modules_do_not_import_postgres() -> None:
    """Handler, claim, and RunTask modules do not import psycopg, db, or rds_sync."""
    for name in LAMBDA_MODULES:
        path = SOURCE / name
        text = path.read_text(encoding="utf-8")
        assert "psycopg" not in text
        assert "rds_sync" not in text
        modules = _imported_modules(text)
        for imported in modules:
            for forbidden in FORBIDDEN:
                assert imported != forbidden and not imported.startswith(forbidden + ".")


def test_importing_the_handler_does_not_load_postgres() -> None:
    """A fresh interpreter that imports the handler does not load psycopg or db."""
    script = """
import sys
import dispatcher.handler
import dispatcher.dispatch
import dispatcher.claims
import dispatcher.fargate
import dispatcher.plan
import dispatcher.points
import dispatcher.schedule_doc
bad = [
    name
    for name in sys.modules
    if name == "psycopg"
    or name.startswith("psycopg.")
    or name == "db"
    or name.startswith("db.")
    or name == "dispatcher.rds_sync"
    or name == "dispatcher.live_lines"
    or name.startswith("dispatcher.live_lines.")
    or name == "dispatcher.snapshot_task"
    or name.startswith("dispatcher.snapshot_task.")
]
print("\\n".join(bad))
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == ""


def test_rds_sync_module_imports_psycopg() -> None:
    """The Fargate helper is the module that loads the database driver."""
    text = (SOURCE / "rds_sync.py").read_text(encoding="utf-8")
    assert "psycopg" in text
    script = """
import sys
import dispatcher.rds_sync
print("yes" if "psycopg" in sys.modules else "no")
"""
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "yes"


def _imported_modules(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return found
