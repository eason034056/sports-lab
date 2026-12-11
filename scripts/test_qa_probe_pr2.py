"""Adversarial probes for scripts/check_no_data.py and scripts/check_qa_gate.py.

An xfail marks a case the current code accepts and the assertion says it should
reject. strict=True so the suite turns red when that case starts being rejected.

Commit bbe3f7c skipped whole directories named .git, .venv, venv, node_modules,
__pycache__, and .pytest_cache, and it skipped secret scanning when a path
component was exactly "test" or the filename started with "test_". That secret
skip did not apply to the directory name "tests", and data-extension checks
still ran for test files. HEAD does not keep those skips.
"""

import contextlib
import io
import json
import os
import subprocess
from pathlib import Path

import pytest

HEAD_SHA = "abc1234" + ("0" * 33)
OTHER_SHA = "abc1234" + ("f" * 33)
REPO_ROOT = Path(__file__).resolve().parents[1]
LIMIT = 20 * 1024


def gap(value, reason, test_id=None):
    return pytest.param(
        value,
        id=test_id,
        marks=pytest.mark.xfail(strict=True, reason=reason),
    )


def violations(root: Path) -> list[str]:
    from check_no_data import check_tree

    return check_tree(root)


def assert_blocked(root: Path) -> None:
    found = violations(root)
    assert found


def synthetic(root: Path) -> Path:
    path = root / "tests" / "fixtures" / "synthetic"
    path.mkdir(parents=True)
    return path


def large_csv() -> bytes:
    return b"a,b\n" + (b"1,2\n" * 8000)


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def write_event(tmp_path: Path, body: str, sha: str, extra: dict | None = None) -> Path:
    event = {"pull_request": {"body": body, "head": {"sha": sha}}}
    if extra:
        event.update(extra)
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    return path


def gate(tmp_path: Path, body: str, sha: str, extra: dict | None = None) -> bool:
    from check_qa_gate import check_qa_approval

    path = write_event(tmp_path, body, sha, extra)
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        return check_qa_approval(str(path))


def workflow(name: str) -> str:
    return (REPO_ROOT / ".github" / "workflows" / name).read_text()


def fake_key(n: int = 32) -> str:
    alphabet = "ab"
    return (alphabet * ((n // 2) + 1))[:n]


# --- data extensions, including case, archives, and suffix tricks ---


@pytest.mark.parametrize(
    "filename",
    [
        "odds.csv",
        "odds.parquet",
        "odds.zip",
        "odds.gz",
        "odds.tar",
        "odds.pkl",
        "odds.feather",
        "odds.db",
        "odds.sqlite",
        "odds.h5",
        "odds.json.gz",
        "odds.csv.gz",
        "odds.sql.gz",
        gap("odds.CSV", "suffix compare is case-sensitive; .CSV is not blocked"),
        gap("odds.Parquet", "suffix compare is case-sensitive; .Parquet is not blocked"),
        gap("odds.ZIP", "suffix compare is case-sensitive; .ZIP is not blocked"),
        gap("odds.GZ", "suffix compare is case-sensitive; .GZ is not blocked"),
        gap("odds.TAR", "suffix compare is case-sensitive; .TAR is not blocked"),
        gap("odds.PKL", "suffix compare is case-sensitive; .PKL is not blocked"),
        gap("odds.FEATHER", "suffix compare is case-sensitive; .FEATHER is not blocked"),
        gap("odds.DB", "suffix compare is case-sensitive; .DB is not blocked"),
        gap("odds.SQLITE", "suffix compare is case-sensitive; .SQLITE is not blocked"),
        gap("odds.H5", "suffix compare is case-sensitive; .H5 is not blocked"),
        gap("odds.JSONL", "suffix compare is case-sensitive; .JSONL is not blocked"),
        gap("odds.NDJSON", "suffix compare is case-sensitive; .NDJSON is not blocked"),
        gap("odds.7z", ".7z is not in DATA_EXTENSIONS"),
        gap("odds.npy", ".npy is not in DATA_EXTENSIONS (.npz is)"),
        gap("odds.sqlite3", ".sqlite3 is not in DATA_EXTENSIONS (.sqlite and .db are)"),
        gap("odds.pickle", ".pickle is not in DATA_EXTENSIONS (.pkl is)"),
        gap("odds.tsv", ".tsv is not in DATA_EXTENSIONS"),
        gap("odds.hdf5", ".hdf5 is not in DATA_EXTENSIONS (.h5 is)"),
        gap("odds.csv.7z", "only the final suffix is checked, and .7z is not blocked"),
        gap("odds.sql.GZ", "compound .sql.gz is listed, but the final suffix .GZ is not"),
    ],
)
def test_data_filename_is_blocked(tmp_path, filename):
    (tmp_path / filename).write_bytes(b"a,b\n1,2\n")
    assert_blocked(tmp_path)


@pytest.mark.parametrize(
    "filename",
    [
        gap(
            "odds.csv.txt",
            "only the final suffix is checked; .csv.txt is treated as .txt",
        ),
        gap(
            "frame.parquet.txt",
            "only the final suffix is checked; .parquet.txt is treated as .txt",
        ),
        gap(
            "odds.csv.",
            "a trailing dot makes Path.suffix empty, so .csv. is not a blocked extension",
            "trailing-dot",
        ),
        gap(
            "odds.csv ",
            "a trailing space makes the suffix '.csv ', which is not '.csv'",
            "trailing-space",
        ),
        gap(
            ".csv",
            "a file whose name is .csv has an empty Path.suffix and is not blocked",
            "dotfile",
        ),
    ],
)
def test_suffix_trick_filename_is_blocked(tmp_path, filename):
    (tmp_path / filename).write_bytes(large_csv())
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="fullwidth dot is not a suffix separator, so data．csv is extensionless",
)
def test_fullwidth_dot_csv_name_is_blocked(tmp_path):
    (tmp_path / ("data" + "\uff0e" + "csv")).write_bytes(b"a,b\n1,2\n")
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="cyrillic es in the suffix is not equal to .csv",
)
def test_cyrillic_es_csv_suffix_is_blocked(tmp_path):
    (tmp_path / ("data." + "\u0441" + "sv")).write_bytes(b"a,b\n1,2\n")
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="files with no extension are never treated as data",
)
def test_extensionless_csv_payload_is_blocked(tmp_path):
    (tmp_path / "odds_dump").write_bytes(large_csv())
    assert_blocked(tmp_path)


# --- size, rename into allowed suffixes, fixture directory ---


def test_large_csv_renamed_to_json_in_synthetic_fixtures_is_blocked(tmp_path):
    path = synthetic(tmp_path) / "rows.json"
    path.write_bytes(large_csv())
    assert path.stat().st_size > LIMIT
    assert_blocked(tmp_path)


def test_large_parquet_magic_renamed_to_json_is_blocked(tmp_path):
    path = synthetic(tmp_path) / "frame.json"
    path.write_bytes(b"PAR1" + (b"\x00" * 30000))
    assert_blocked(tmp_path)


def test_json_of_20481_bytes_is_blocked_inside_and_outside_fixtures(tmp_path):
    (tmp_path / "outside.json").write_bytes(b"x" * (LIMIT + 1))
    (synthetic(tmp_path) / "inside.json").write_bytes(b"x" * (LIMIT + 1))
    found = violations(tmp_path)
    assert len(found) == 2


def test_json_of_exactly_20480_bytes_is_not_over_the_limit(tmp_path):
    """The check is size > 20480, so a JSON file of exactly 20 KiB is allowed."""
    (tmp_path / "exact.json").write_bytes(b"x" * LIMIT)
    (synthetic(tmp_path) / "exact.json").write_bytes(b"x" * LIMIT)
    assert violations(tmp_path) == []


@pytest.mark.xfail(
    strict=True,
    reason=".JSON is not the suffix .json, so the 20KB JSON cap does not apply",
)
def test_uppercase_json_over_20kib_is_blocked(tmp_path):
    (synthetic(tmp_path) / "rows.JSON").write_bytes(large_csv())
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason=".txt has no size cap, including under tests/fixtures/synthetic",
)
def test_large_csv_renamed_to_txt_in_synthetic_fixtures_is_blocked(tmp_path):
    path = synthetic(tmp_path) / "rows.txt"
    path.write_bytes(large_csv())
    assert path.stat().st_size > LIMIT
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason=".md has no size cap, including under tests/fixtures/synthetic",
)
def test_large_csv_renamed_to_md_in_synthetic_fixtures_is_blocked(tmp_path):
    path = synthetic(tmp_path) / "rows.md"
    path.write_bytes(large_csv())
    assert path.stat().st_size > LIMIT
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="parquet bytes renamed to .txt are not sniffed and .txt is not size-capped",
)
def test_parquet_magic_renamed_to_txt_is_blocked(tmp_path):
    path = synthetic(tmp_path) / "frame.txt"
    path.write_bytes(b"PAR1" + (b"\x00" * 30000))
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="CSV text in a .txt file outside the fixture directory is still accepted",
)
def test_csv_text_with_txt_suffix_outside_fixtures_is_blocked(tmp_path):
    (tmp_path / "odds.txt").write_text("a,b\n1,2\n3,4\n5,6\n")
    assert_blocked(tmp_path)


def test_small_csv_text_inside_synthetic_txt_is_the_fixture_exemption(tmp_path):
    """Content is not sniffed. A small CSV table named .txt in the fixture dir is allowed."""
    (synthetic(tmp_path) / "rows.txt").write_text("a,b\n1,2\n3,4\n")
    assert violations(tmp_path) == []


def test_csv_extension_blocked_in_synthetic_fixtures(tmp_path):
    (synthetic(tmp_path) / "rows.csv").write_text("a,b\n1,2\n")
    assert_blocked(tmp_path)


def test_path_traversal_out_of_synthetic_dir_is_blocked(tmp_path):
    fixture = synthetic(tmp_path)
    trick = fixture / ".." / ".." / "odds.csv"
    trick.write_text("a,b\n1,2\n")
    assert trick.resolve() == (tmp_path / "tests" / "odds.csv").resolve()
    assert_blocked(tmp_path)


def test_synthetic_evil_and_syntheticx_directories_do_not_exempt_csv(tmp_path):
    evil = tmp_path / "foo" / "tests" / "fixtures" / "synthetic_evil"
    almost = tmp_path / "tests" / "fixtures" / "syntheticX"
    evil.mkdir(parents=True)
    almost.mkdir(parents=True)
    (evil / "odds.csv").write_text("a,b\n1,2\n")
    (almost / "odds.csv").write_text("a,b\n1,2\n")
    assert len(violations(tmp_path)) == 2


@pytest.mark.xfail(
    strict=True,
    reason="unresolved '..' still matches tests/fixtures/synthetic in the helper",
)
def test_unresolved_dotdot_is_not_classified_as_synthetic_fixture(tmp_path):
    from check_no_data import is_in_synthetic_fixture_dir

    path = tmp_path / "tests" / "fixtures" / "synthetic" / ".." / ".." / "odds.csv"
    assert is_in_synthetic_fixture_dir(path, tmp_path) is False


@pytest.mark.xfail(
    strict=True,
    reason="a .txt symlink is judged by its own name; the outside CSV target is allowed",
)
def test_txt_symlink_out_of_fixtures_is_blocked(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside.csv"
    outside.write_bytes(large_csv())
    link = synthetic(tmp_path) / "rows.txt"
    os.symlink(outside, link)
    try:
        assert_blocked(tmp_path)
    finally:
        outside.unlink(missing_ok=True)


def test_csv_symlink_is_blocked(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside.csv"
    outside.write_text("a,b\n1,2\n")
    os.symlink(outside, tmp_path / "odds.csv")
    try:
        assert_blocked(tmp_path)
    finally:
        outside.unlink(missing_ok=True)


# --- directory names, git index, venv/test skips ---


@pytest.mark.parametrize(
    "dirname",
    [
        "data",
        "raw",
        "dumps",
        "odds-history-raw",
        gap("Data", "blocked directory names are case-sensitive"),
        gap("RAW", "blocked directory names are case-sensitive"),
        gap("Dumps", "blocked directory names are case-sensitive"),
        gap("Odds-History-Raw", "blocked directory names are case-sensitive"),
    ],
)
def test_blocked_directory_name_is_blocked(tmp_path, dirname):
    folder = tmp_path / dirname
    folder.mkdir()
    (folder / "note.txt").write_text("not a spreadsheet\n")
    assert_blocked(tmp_path)


def test_tracked_csv_in_venv_node_modules_and_test_names_is_blocked(tmp_path):
    """HEAD still checks these. bbe3f7c skipped the directory names entirely."""
    (tmp_path / "README.md").write_text("hi\n")
    tracked = []
    for folder in ("venv", ".venv", "node_modules", "__pycache__", ".pytest_cache"):
        (tmp_path / folder).mkdir()
        rel = f"{folder}/odds.csv"
        (tmp_path / folder / "odds.csv").write_text("a,b\n1,2\n")
        tracked.append(rel)
    (tmp_path / "test_odds.csv").write_text("a,b\n1,2\n")
    tracked.append("test_odds.csv")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "odds.csv").write_text("a,b\n1,2\n")
    tracked.append("tests/odds.csv")
    gitignore = "venv/\n.venv/\nnode_modules/\n__pycache__/\n.pytest_cache/\n*.csv\n"
    (tmp_path / ".gitignore").write_text(gitignore)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "README.md")
    git(tmp_path, "add", "-f", *tracked)
    found_paths = {item.split(":", 1)[0] for item in violations(tmp_path)}
    assert set(tracked) <= found_paths


@pytest.mark.xfail(
    strict=True,
    reason="a force-added odds.CSV inside an ignored venv/ directory is tracked and still accepted",
)
def test_force_added_uppercase_csv_inside_ignored_venv_is_blocked(tmp_path):
    (tmp_path / "README.md").write_text("hi\n")
    (tmp_path / "venv").mkdir()
    (tmp_path / "venv" / "odds.CSV").write_text("a,b\n1,2\n")
    (tmp_path / ".gitignore").write_text("venv/\n*.csv\n*.CSV\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "README.md")
    git(tmp_path, "add", "-f", "venv/odds.CSV")
    assert "venv/odds.CSV" in git(tmp_path, "ls-files")
    assert_blocked(tmp_path)


def test_untracked_csv_is_ignored_when_the_index_is_nonempty(tmp_path):
    """Claimed contract: once git ls-files returns anything, only tracked files are checked."""
    (tmp_path / "README.md").write_text("hi\n")
    (tmp_path / "odds.csv").write_text("a,b\n1,2\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "README.md")
    assert violations(tmp_path) == []


def test_empty_git_index_falls_back_to_walking_the_worktree(tmp_path):
    (tmp_path / "odds.csv").write_text("a,b\n1,2\n")
    git(tmp_path, "init", "-q")
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="a tracked gitlink hides every file inside that directory, including odds.csv on disk",
)
def test_gitlink_hides_nested_data_file(tmp_path):
    (tmp_path / "README.md").write_text("hi\n")
    nested = tmp_path / "nested"
    nested.mkdir()
    git(nested, "init", "-q")
    (nested / "odds.csv").write_text("a,b\n1,2\n")
    git(nested, "add", "odds.csv")
    git(
        nested,
        "-c",
        "user.email=probe@example.com",
        "-c",
        "user.name=probe",
        "commit",
        "-q",
        "-m",
        "nested",
    )
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "README.md", "nested")
    listing = git(tmp_path, "ls-files", "-s")
    assert "160000" in listing
    assert_blocked(tmp_path)


def test_secret_in_test_named_file_is_blocked(tmp_path):
    """bbe3f7c skipped secret scans for test_* names. HEAD scans them."""
    (tmp_path / "test_keys.py").write_text(f'ODDS_API_KEY = "{fake_key()}"\n')
    folder = tmp_path / "test"
    folder.mkdir()
    (folder / "cfg.py").write_text(f'ODDS_API_KEY = "{fake_key()}"\n')
    assert len(violations(tmp_path)) == 2


# --- secret patterns ---


def test_odds_api_key_assignment_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'ODDS_API_KEY = "{fake_key()}"\n')
    assert_blocked(tmp_path)


def test_api_key_camel_case_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'apiKey = "{fake_key()}"\n')
    assert_blocked(tmp_path)


def test_balldontlie_env_name_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'BALLDONTLIE_API_KEY = "{fake_key()}"\n')
    assert_blocked(tmp_path)


def test_plain_postgres_dsn_is_blocked(tmp_path):
    (tmp_path / "db.py").write_text('DB = "postgresql://user:password@localhost/db"\n')
    assert_blocked(tmp_path)


@pytest.mark.parametrize(
    "header",
    [
        "-----BEGIN PRIVATE KEY-----",
        "-----BEGIN RSA PRIVATE KEY-----",
        "-----BEGIN EC PRIVATE KEY-----",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
    ],
)
def test_private_key_header_is_blocked(tmp_path, header):
    (tmp_path / "key.pem").write_text(header + "\nAAAA\n")
    assert_blocked(tmp_path)


def test_akia_access_key_is_blocked(tmp_path):
    (tmp_path / "aws.py").write_text('AWS_KEY = "AKIAIOSFODNN7EXAMPLE"\n')
    assert_blocked(tmp_path)


@pytest.mark.parametrize(
    "filename",
    [
        gap("sample.json", "small synthetic fixtures skip the secret scan entirely"),
        gap("sample.txt", "small synthetic fixtures skip the secret scan entirely"),
        gap("sample.md", "small synthetic fixtures skip the secret scan entirely"),
    ],
)
def test_secret_in_small_synthetic_fixture_is_blocked(tmp_path, filename):
    text = f'ODDS_API_KEY = "{fake_key()}"\n'
    path = synthetic(tmp_path) / filename
    path.write_text(text)
    assert path.stat().st_size <= LIMIT
    assert_blocked(tmp_path)


def test_secret_in_large_synthetic_markdown_is_blocked(tmp_path):
    text = f'ODDS_API_KEY = "{fake_key()}"\n' + ("x" * 30000)
    (synthetic(tmp_path) / "notes.md").write_text(text)
    assert_blocked(tmp_path)


@pytest.mark.xfail(strict=True, reason="ODDS_API_KEY match is case-sensitive")
def test_lowercase_odds_api_key_name_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'odds_api_key = "{fake_key()}"\n')
    assert_blocked(tmp_path)


@pytest.mark.xfail(strict=True, reason="generic API_KEY is not one of the name alternatives")
def test_uppercase_api_key_name_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'API_KEY = "{fake_key()}"\n')
    assert_blocked(tmp_path)


@pytest.mark.xfail(strict=True, reason="api_key with an underscore is not the apiKey alternative")
def test_snake_case_api_key_name_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'api_key = "{fake_key()}"\n')
    assert_blocked(tmp_path)


@pytest.mark.xfail(strict=True, reason="BALLDONTLIE match is case-sensitive")
def test_lowercase_balldontlie_name_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'balldontlie_api_key = "{fake_key()}"\n')
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="the hex run must be exactly 32 characters; 31 hex digits do not match",
)
def test_31_hex_odds_api_key_is_blocked(tmp_path):
    (tmp_path / "cfg.py").write_text(f'ODDS_API_KEY = "{fake_key(31)}"\n')
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="SQLAlchemy driver URLs such as postgresql+psycopg2:// are not the postgres:// pattern",
)
def test_sqlalchemy_postgres_dsn_is_blocked(tmp_path):
    (tmp_path / "db.py").write_text('DB = "postgresql+psycopg2://user:password@localhost/db"\n')
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True, reason="BEGIN ENCRYPTED PRIVATE KEY is not one of the PEM alternatives"
)
def test_encrypted_private_key_header_is_blocked(tmp_path):
    (tmp_path / "key.pem").write_text("-----BEGIN ENCRYPTED PRIVATE KEY-----\nAAAA\n")
    assert_blocked(tmp_path)


@pytest.mark.xfail(strict=True, reason="BEGIN DSA PRIVATE KEY is not one of the PEM alternatives")
def test_dsa_private_key_header_is_blocked(tmp_path):
    (tmp_path / "key.pem").write_text("-----BEGIN DSA PRIVATE KEY-----\nAAAA\n")
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True, reason="the PEM pattern requires exactly one space in BEGIN PRIVATE KEY"
)
def test_private_key_header_with_two_spaces_is_blocked(tmp_path):
    (tmp_path / "key.pem").write_text("-----BEGIN  PRIVATE KEY-----\nAAAA\n")
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True, reason="AWS temporary keys use the ASIA prefix, and only AKIA is matched"
)
def test_asia_temporary_access_key_is_blocked(tmp_path):
    (tmp_path / "aws.py").write_text('AWS_KEY = "ASIAIOSFODNN7EXAMPLE"\n')
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="read_text drops non-utf8 sequences, so a utf-16 assignment is not scanned as text",
)
def test_utf16_odds_api_key_assignment_is_blocked(tmp_path):
    text = f'ODDS_API_KEY = "{fake_key()}"\n'
    (tmp_path / "cfg.py").write_bytes(text.encode("utf-16"))
    assert_blocked(tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="the violation string includes the matched secret text, which CI then prints",
)
def test_secret_violation_does_not_echo_matched_text(tmp_path):
    token = fake_key()
    (tmp_path / "cfg.py").write_text(f'ODDS_API_KEY = "{token}"\n')
    found = violations(tmp_path)
    leaked = any(token in item for item in found)
    assert leaked is False


# --- QA gate spoofs ---


def test_head_and_other_sha_share_a_seven_char_prefix():
    assert len(HEAD_SHA) == 40
    assert len(OTHER_SHA) == 40
    assert HEAD_SHA != OTHER_SHA
    assert HEAD_SHA.startswith(HEAD_SHA[:7])
    assert OTHER_SHA.startswith(HEAD_SHA[:7])


@pytest.mark.parametrize("prefix", ["", "a", "ab", "abc", "abc123"])
def test_short_or_empty_sha_prefix_is_rejected(tmp_path, prefix):
    body = f"- [x] QA approved at {prefix}\n"
    assert gate(tmp_path, body, HEAD_SHA) is False


def test_uppercase_hex_prefix_is_accepted(tmp_path):
    assert gate(tmp_path, "- [x] QA approved at ABC1234\n", HEAD_SHA) is True


def test_uppercase_checkbox_is_accepted(tmp_path):
    assert gate(tmp_path, "- [x] QA approved at abc1234\n", HEAD_SHA) is True


def test_asterisk_task_list_is_rejected(tmp_path):
    assert gate(tmp_path, "* [x] QA approved at abc1234\n", HEAD_SHA) is False


def test_plus_task_list_is_rejected(tmp_path):
    assert gate(tmp_path, "+ [x] QA approved at abc1234\n", HEAD_SHA) is False


@pytest.mark.parametrize(
    "body",
    [
        "-  [x] QA approved at abc1234\n",
        "- [x]  QA approved at abc1234\n",
        "- [x] QA approved at  abc1234\n",
        "- [x] QA approved at\tabc1234\n",
        "- [ x ] QA approved at abc1234\n",
    ],
)
def test_extra_internal_whitespace_is_rejected(tmp_path, body):
    assert gate(tmp_path, body, HEAD_SHA) is False


def test_indented_checkbox_is_accepted(tmp_path):
    body = "    - [x] QA approved at abc1234\n"
    assert gate(tmp_path, body, HEAD_SHA) is True


@pytest.mark.parametrize(
    "body",
    [
        "– [x] QA approved at abc1234\n",
        "- [ｘ] QA approved at abc1234\n",
        "- [х] QA approved at abc1234\n",
        "- [x] QA approved at\u00a0abc1234\n",
        "- [x] QA approved at a\u200bbc1234\n",
        "- [x] QA approved at ａｂｃ１２３４\n",
    ],
)
def test_unicode_lookalike_approval_is_rejected(tmp_path, body):
    assert gate(tmp_path, body, HEAD_SHA) is False


def test_sha_that_does_not_share_a_prefix_is_rejected(tmp_path):
    assert gate(tmp_path, "- [x] QA approved at fffffff\n", HEAD_SHA) is False


def test_top_level_sha_field_is_not_the_head(tmp_path):
    """The gate reads pull_request.head.sha, not a top-level sha."""
    approved = gate(
        tmp_path,
        "- [x] QA approved at abc1234\n",
        "ffffffffffffffffffffffffffffffffffffffff",
        extra={"sha": HEAD_SHA},
    )
    assert approved is False


def test_missing_head_sha_is_rejected(tmp_path):
    from check_qa_gate import check_qa_approval

    path = tmp_path / "event.json"
    path.write_text(
        json.dumps({"pull_request": {"body": "- [x] QA approved at abc1234\n", "head": {}}})
    )
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        assert check_qa_approval(str(path)) is False


def test_valid_line_before_a_stale_line_is_accepted(tmp_path):
    body = "- [x] QA approved at abc1234\n- [x] QA approved at fffffff\n"
    assert gate(tmp_path, body, HEAD_SHA) is True


def test_unchecked_line_before_a_valid_line_is_accepted(tmp_path):
    body = "- [ ] QA approved at fffffff\n- [x] QA approved at abc1234\n"
    assert gate(tmp_path, body, HEAD_SHA) is True


@pytest.mark.xfail(
    strict=True,
    reason="re.search keeps the first checked line, so an earlier stale SHA wins",
)
def test_later_valid_line_overrides_earlier_stale_line(tmp_path):
    body = "- [x] QA approved at fffffff\n- [x] QA approved at abc1234\n"
    assert gate(tmp_path, body, HEAD_SHA) is True


@pytest.mark.xfail(
    strict=True,
    reason="a 7-hex prefix matches every SHA that shares those characters",
)
def test_seven_char_prefix_does_not_approve_every_sha_with_that_prefix(tmp_path):
    body = "- [x] QA approved at abc1234\n"
    assert HEAD_SHA.startswith("abc1234")
    assert OTHER_SHA.startswith("abc1234")
    assert gate(tmp_path, body, HEAD_SHA) is False
    assert gate(tmp_path, body, OTHER_SHA) is False


@pytest.mark.xfail(
    strict=True,
    reason="the approval regex matches inside an HTML comment, which the rendered PR hides",
)
def test_html_comment_does_not_approve(tmp_path):
    body = "- [ ] QA approved at abc1234\n<!-- - [x] QA approved at abc1234 -->\n"
    assert gate(tmp_path, body, HEAD_SHA) is False


@pytest.mark.xfail(strict=True, reason="the approval regex matches inside a fenced code block")
def test_code_fence_does_not_approve(tmp_path):
    body = "```\n- [x] QA approved at abc1234\n```\n"
    assert gate(tmp_path, body, HEAD_SHA) is False


@pytest.mark.xfail(strict=True, reason="the approval regex matches inside an inline code span")
def test_inline_code_does_not_approve(tmp_path):
    body = "See `- [x] QA approved at abc1234` for the syntax.\n"
    assert gate(tmp_path, body, HEAD_SHA) is False


@pytest.mark.xfail(
    strict=True,
    reason="the approval regex matches a blockquote and does not require a task-list item",
)
def test_blockquote_does_not_approve(tmp_path):
    body = "> - [x] QA approved at abc1234\n"
    assert gate(tmp_path, body, HEAD_SHA) is False


@pytest.mark.xfail(
    strict=True, reason="the approval regex is not anchored, so it matches mid-sentence"
)
def test_mid_sentence_approval_is_rejected(tmp_path):
    body = "Ship it - [x] QA approved at abc1234 after a quick look.\n"
    assert gate(tmp_path, body, HEAD_SHA) is False


# --- workflow text ---


def test_workflows_do_not_use_pull_request_target():
    for name in ("ci.yml", "qa-gate.yml"):
        assert "pull_request_target" not in workflow(name)


def test_qa_gate_reruns_on_edit_and_synchronize():
    text = workflow("qa-gate.yml")
    types_line = next(line for line in text.splitlines() if "types:" in line)
    assert "edited" in types_line
    assert "synchronize" in types_line
    assert "pull_request:" in text


def test_qa_gate_permissions_are_contents_read():
    text = workflow("qa-gate.yml")
    assert "permissions:" in text
    assert "contents: read" in text


def test_workflows_do_not_reference_a_secrets_context():
    for name in ("ci.yml", "qa-gate.yml"):
        assert "secrets." not in workflow(name)


def test_data_guard_job_checks_the_repository_root():
    text = workflow("ci.yml")
    assert "uv run python scripts/check_no_data.py ." in text


@pytest.mark.xfail(
    strict=True,
    reason="ci.yml has no permissions block, so the job token keeps the repository default",
)
def test_ci_workflow_declares_least_privilege_permissions():
    assert "permissions:" in workflow("ci.yml")


@pytest.mark.xfail(
    strict=True,
    reason="actions/checkout, setup-uv, setup-node, and pnpm/action-setup are floating major tags",
)
def test_github_actions_are_pinned_to_commit_shas():
    for name in ("ci.yml", "qa-gate.yml"):
        for line in workflow(name).splitlines():
            if "uses:" not in line:
                continue
            ref = line.split("@", 1)[1].strip().strip('"').strip("'")
            assert len(ref) == 40
            assert all(char in "0123456789abcdef" for char in ref)


@pytest.mark.xfail(
    strict=True,
    reason="qa-gate checks out the PR and executes that tree's scripts/check_qa_gate.py",
)
def test_qa_gate_workflow_runs_script_from_the_base_ref():
    text = workflow("qa-gate.yml")
    assert "ref: ${{ github.event.pull_request.base.sha }}" in text


@pytest.mark.xfail(
    strict=True,
    reason="data-guard checks out the PR and executes that tree's scripts/check_no_data.py",
)
def test_data_guard_workflow_runs_script_from_the_base_ref():
    text = workflow("ci.yml")
    assert "ref: ${{ github.event.pull_request.base.sha }}" in text


@pytest.mark.xfail(
    strict=True,
    reason="the diff follow-up uses whitespace xargs and an unquoted github.base_ref",
)
def test_data_guard_diff_scan_is_null_delimited_and_quoted():
    text = workflow("ci.yml")
    assert "xargs -0" in text
    assert "${{ github.base_ref }}" not in text
