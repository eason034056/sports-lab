#!/usr/bin/env python3
"""Data guard script - prevents data files and secrets from being committed."""

import re
import subprocess
import sys
from pathlib import Path

DATA_EXTENSIONS = {
    ".csv",
    ".parquet",
    ".feather",
    ".arrow",
    ".xlsx",
    ".xls",
    ".pdf",
    ".sqlite",
    ".db",
    ".dump",
    ".sql.gz",
    ".pkl",
    ".jsonl",
    ".ndjson",
    ".npz",
    ".h5",
    ".zip",
    ".gz",
    ".tar",
}

BLOCKED_DIRS = {"data", "raw", "dumps", "odds-history-raw"}

ALLOWED_FIXTURE_EXTENSIONS = {".json", ".txt", ".md"}

JSON_SIZE_LIMIT = 20 * 1024

SECRET_PATTERNS = [
    (
        r"(?:apiKey|ODDS_API_KEY|BALLDONTLIE[_A-Z]*)[\"'\s]*[:=][\"'\s]*[0-9a-fA-F]{32}",
        "API key",
    ),
    (r"AKIA[0-9A-Z]{16}", "AWS access key"),
    (r"postgres(?:ql)?://[^:]+:[^@]+@", "PostgreSQL DSN with password"),
    (r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", "private key"),
]


def is_in_synthetic_fixture_dir(path: Path, root: Path) -> bool:
    """Check if path is in tests/fixtures/synthetic/ directory."""
    try:
        rel_path = path.relative_to(root)
        path_parts = rel_path.parts
        for i in range(len(path_parts) - 3):
            if (
                path_parts[i] == "tests"
                and path_parts[i + 1] == "fixtures"
                and path_parts[i + 2] == "synthetic"
            ):
                return True
        return False
    except (ValueError, IndexError):
        return False


def get_tracked_files(root: Path) -> set[Path]:
    """Get all git-tracked files in the repository."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        files = set()
        for file_str in result.stdout.split("\0"):
            if file_str:
                files.add(root / file_str)
        return files
    except (subprocess.CalledProcessError, FileNotFoundError):
        return set()


def check_tree(root: Path) -> list[str]:
    """Check a tree for data files and secrets. Returns list of violations."""
    violations = []
    root = Path(root).resolve()

    tracked_files = get_tracked_files(root)
    if not tracked_files:
        for path in root.rglob("*"):
            if path.is_file():
                tracked_files.add(path)

    for path in tracked_files:
        if not path.is_file():
            continue

        try:
            rel_path = path.relative_to(root)
        except ValueError:
            continue

        path_str = str(rel_path)

        if any(blocked in path.parts for blocked in BLOCKED_DIRS):
            violations.append(f"{path_str}: file in blocked directory")
            continue

        if path.suffix in DATA_EXTENSIONS:
            violations.append(f"{path_str}: blocked data extension {path.suffix}")
            continue

        if path.name == ".env" or (path.name.startswith(".env.") and path.name != ".env.example"):
            violations.append(f"{path_str}: environment file")
            continue

        is_in_fixture = is_in_synthetic_fixture_dir(path, root)

        if path.suffix == ".json":
            size = path.stat().st_size
            if size > JSON_SIZE_LIMIT:
                violations.append(
                    f"{path_str}: JSON file over 20KB ({size} bytes), "
                    f"{'inside' if is_in_fixture else 'outside'} fixtures"
                )

        if is_in_fixture and path.suffix in ALLOWED_FIXTURE_EXTENSIONS:
            size = path.stat().st_size
            if size <= JSON_SIZE_LIMIT:
                continue

        try:
            content = path.read_text(errors="ignore")
            for pattern, secret_type in SECRET_PATTERNS:
                match = re.search(pattern, content)
                if match:
                    matched_text = match.group(0)[:50]
                    violations.append(
                        f"{path_str}: contains secret-like pattern ({secret_type}): "
                        f"{matched_text}..."
                    )
                    break
        except Exception:
            pass

    return violations


def main():
    """Run data guard check on repository root or specified paths."""
    if len(sys.argv) > 1:
        paths = [Path(p) for p in sys.argv[1:]]
    else:
        paths = [Path.cwd()]

    all_violations = []
    for path in paths:
        if path.is_file():
            violations = check_tree(path.parent)
            violations = [v for v in violations if path.name in v]
        else:
            violations = check_tree(path)
        all_violations.extend(violations)

    if all_violations:
        print("Data guard violations found:", file=sys.stderr)
        for violation in all_violations:
            print(f"  - {violation}", file=sys.stderr)
        sys.exit(1)
    else:
        print("Data guard check passed")
        sys.exit(0)


if __name__ == "__main__":
    main()
