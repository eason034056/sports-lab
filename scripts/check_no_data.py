#!/usr/bin/env python3
"""Data guard script - prevents data files and secrets from being committed."""

import re
import subprocess
import sys
from pathlib import Path

DATA_EXTENSIONS = {
    ".csv",
    ".tsv",
    ".parquet",
    ".parq",
    ".feather",
    ".arrow",
    ".xlsx",
    ".xls",
    ".pdf",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".dump",
    ".sql.gz",
    ".pkl",
    ".pickle",
    ".jsonl",
    ".ndjson",
    ".npz",
    ".npy",
    ".h5",
    ".hdf5",
    ".zip",
    ".7z",
    ".gz",
    ".bz2",
    ".xz",
    ".tar",
}

BLOCKED_DIRS = {"data", "raw", "dumps", "odds-history-raw"}

ALLOWED_FIXTURE_EXTENSIONS = {".json", ".txt", ".md"}

TEXT_SIZE_SUFFIXES = {".json", ".txt", ".md"}

SIZE_LIMIT = 20 * 1024

# Homoglyphs that disguise a dotted data extension.
_NAME_TRANSLATION = str.maketrans({"\uff0e": ".", "\u0441": "c", "\u0421": "c"})

SECRET_PATTERNS = [
    (
        r"(?i)(?:odds[_-]?api[_-]?key|balldontlie[a-z0-9_]*|api[_-]?key)"
        r"[\"'\s]*[:=][\"'\s]*[0-9a-f]{31,}",
        "API key",
    ),
    (r"(?:AKIA|ASIA)[0-9A-Z]{16}", "AWS access key"),
    (
        r"postgres(?:ql)?(?:\+[A-Za-z0-9]+)?://[^:\s]+:[^@\s]+@",
        "PostgreSQL DSN with password",
    ),
    (
        r"-----BEGIN +(?:(?:RSA|EC|OPENSSH|DSA|ENCRYPTED) +)?PRIVATE KEY-----",
        "private key",
    ),
]


def normalized_name(name: str) -> str:
    """Fold homoglyphs and drop trailing spaces or dots from a file name."""
    return name.translate(_NAME_TRANSLATION).rstrip(" \t.")


def matched_data_extension(name: str) -> str | None:
    """Return the blocked extension hidden in a file name, if any."""
    cleaned = normalized_name(name).lower()
    if cleaned in DATA_EXTENSIONS:
        return cleaned
    parts = cleaned.split(".")
    for index in range(1, len(parts)):
        single = "." + parts[index]
        if single in DATA_EXTENSIONS:
            return single
        compound = "." + ".".join(parts[index:])
        if compound in DATA_EXTENSIONS:
            return compound
    return None


def final_suffix(name: str) -> str:
    """Return the last suffix of a normalized file name."""
    cleaned = normalized_name(name).lower()
    return Path(cleaned).suffix


def is_in_synthetic_fixture_dir(path: Path, root: Path) -> bool:
    """Check if the resolved path is under tests/fixtures/synthetic/."""
    try:
        rel_path = path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    parts = rel_path.parts
    needle = ("tests", "fixtures", "synthetic")
    return any(parts[index : index + 3] == needle for index in range(len(parts) - 2))


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return None


def get_tracked_files(root: Path) -> set[Path] | None:
    """Return tracked files plus files hidden behind gitlinks.

    None means the directory is not a work tree, or the index is empty, so the
    caller walks the work tree instead.
    """
    probe = _git(root, "rev-parse", "--is-inside-work-tree")
    if probe is None or probe.returncode != 0 or probe.stdout.strip() != "true":
        return None

    listed = _git(root, "ls-files", "-z")
    if listed is None or listed.returncode != 0:
        return None
    names = [item for item in listed.stdout.split("\0") if item]
    if not names:
        return None

    files = {root / name for name in names}
    staged = _git(root, "ls-files", "-s", "-z")
    if staged is None or staged.returncode != 0:
        return files
    for item in staged.stdout.split("\0"):
        if not item.startswith("160000 ") or "\t" not in item:
            continue
        gitlink = root / item.split("\t", 1)[1]
        if not gitlink.is_dir():
            continue
        for child in gitlink.rglob("*"):
            if ".git" in child.parts or not child.is_file():
                continue
            files.add(child)
    return files


def _walk_files(root: Path) -> set[Path]:
    files: set[Path] = set()
    for path in root.rglob("*"):
        if ".git" in path.parts or not path.is_file():
            continue
        files.add(path)
    return files


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="ignore")
    return data.decode("utf-8", errors="ignore")


def _looks_like_csv(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    lines = [line for line in _decode_text(data).splitlines() if line.strip()]
    return len(lines) >= 2 and all("," in line for line in lines)


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _secret_hit(data: bytes) -> str | None:
    text = _decode_text(data)
    for pattern, secret_type in SECRET_PATTERNS:
        if re.search(pattern, text):
            return secret_type
    return None


def check_tree(root: Path) -> list[str]:
    """Check a tree for data files and secrets. Returns list of violations."""
    violations: list[str] = []
    root = Path(root).resolve()
    tracked = get_tracked_files(root)
    files = _walk_files(root) if tracked is None else tracked

    for path in sorted(files):
        if not path.is_file():
            continue
        try:
            rel_path = path.relative_to(root)
        except ValueError:
            continue
        path_str = rel_path.as_posix()
        violation = _violation_for(path, rel_path, root, path_str)
        if violation:
            violations.append(violation)
    return violations


def _violation_for(path: Path, rel_path: Path, root: Path, path_str: str) -> str | None:
    if any(part.lower() in BLOCKED_DIRS for part in rel_path.parts):
        return f"{path_str}: blocked directory"

    extension = matched_data_extension(path.name)
    if extension:
        return f"{path_str}: blocked data extension {extension}"

    if path.name == ".env" or (path.name.startswith(".env.") and path.name != ".env.example"):
        return f"{path_str}: environment file"

    try:
        size = path.stat().st_size
    except OSError:
        return None

    suffix = final_suffix(path.name)
    if suffix in TEXT_SIZE_SUFFIXES and size > SIZE_LIMIT:
        return f"{path_str}: file over 20KB"

    data = _read_bytes(path)
    if data is None:
        return None
    if data.startswith(b"PAR1"):
        return f"{path_str}: parquet payload"

    in_fixture = is_in_synthetic_fixture_dir(path, root)
    small_fixture = in_fixture and suffix in ALLOWED_FIXTURE_EXTENSIONS and size <= SIZE_LIMIT
    if not small_fixture and suffix in {".txt", ".md", ""} and _looks_like_csv(data):
        return f"{path_str}: csv payload"

    secret_type = _secret_hit(data)
    if secret_type:
        return f"{path_str}: secret ({secret_type})"
    return None


def _report(violations: list[str]) -> None:
    if violations:
        print("Data guard violations found:", file=sys.stderr)
        for violation in violations:
            print(f"  - {violation}", file=sys.stderr)
        sys.exit(1)
    print("Data guard check passed")
    sys.exit(0)


def _relative_key(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return path.as_posix()


def main() -> None:
    """Run data guard check on repository root or specified paths."""
    args = sys.argv[1:]
    if not args:
        _report(check_tree(Path.cwd()))

    root = Path.cwd()
    violations: list[str] = []
    wanted: set[str] = set()
    for raw in args:
        path = Path(raw)
        if path.is_dir():
            violations.extend(check_tree(path))
            continue
        wanted.add(_relative_key(path, root))
    if wanted:
        for item in check_tree(root):
            if item.split(":", 1)[0] in wanted:
                violations.append(item)
    _report(violations)


if __name__ == "__main__":
    main()
