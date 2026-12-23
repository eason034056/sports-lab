"""``python -m ingest.cli`` must exit through ``main``."""

from __future__ import annotations

import ast
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "src" / "ingest" / "cli.py"


def test_ingest_cli_has_main_guard() -> None:
    """cli.py raises SystemExit(main()) when executed as a script."""
    source = CLI.read_text(encoding="utf-8")
    tree = ast.parse(source)
    guards = [
        node
        for node in tree.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    ]
    assert guards
    rendered = ast.dump(guards[-1])
    assert "SystemExit" in rendered
    assert "main" in rendered
    assert 'if __name__ == "__main__":' in source
    assert "raise SystemExit(main())" in source
