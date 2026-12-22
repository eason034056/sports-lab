"""Tests for check_no_data.py script - written test-first."""


def test_passes_on_clean_tree(tmp_path):
    """Data guard passes on a normal code tree."""
    from check_no_data import check_tree

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hello')")
    (tmp_path / "README.md").write_text("# Project")

    violations = check_tree(tmp_path)
    assert violations == []


def test_fails_on_csv_file(tmp_path):
    """Data guard fails on .csv file."""
    from check_no_data import check_tree

    (tmp_path / "data.csv").write_text("col1,col2\n1,2")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("data.csv" in v and "data extension" in v.lower() for v in violations)


def test_fails_on_parquet_file(tmp_path):
    """Data guard fails on .parquet file."""
    from check_no_data import check_tree

    (tmp_path / "records.parquet").write_text("fake parquet")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("parquet" in v.lower() for v in violations)


def test_fails_on_large_json_outside_fixtures(tmp_path):
    """Data guard fails on .json over 20KB outside fixtures."""
    from check_no_data import check_tree

    large_json = '{"data": "' + ("x" * 25000) + '"}'
    (tmp_path / "large.json").write_text(large_json)

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("large.json" in v and ("20" in v or "size" in v.lower()) for v in violations)


def test_passes_on_small_json_in_fixtures(tmp_path):
    """Data guard passes on small .json in tests/fixtures/synthetic/."""
    from check_no_data import check_tree

    fixtures = tmp_path / "tests" / "fixtures" / "synthetic"
    fixtures.mkdir(parents=True)
    (fixtures / "small.json").write_text('{"test": "data"}')

    violations = check_tree(tmp_path)
    assert violations == []


def test_fails_on_large_json_in_fixtures(tmp_path):
    """Data guard fails on .json over 20KB even in fixtures."""
    from check_no_data import check_tree

    fixtures = tmp_path / "tests" / "fixtures" / "synthetic"
    fixtures.mkdir(parents=True)
    large_json = '{"data": "' + ("x" * 25000) + '"}'
    (fixtures / "large.json").write_text(large_json)

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("large.json" in v for v in violations)


def test_fails_on_data_directory(tmp_path):
    """Data guard fails on files under data/."""
    from check_no_data import check_tree

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "file.txt").write_text("content")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("data/" in v.lower() for v in violations)


def test_fails_on_raw_directory(tmp_path):
    """Data guard fails on files under raw/."""
    from check_no_data import check_tree

    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "file.txt").write_text("content")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("raw/" in v.lower() for v in violations)


def test_fails_on_dumps_directory(tmp_path):
    """Data guard fails on files under dumps/."""
    from check_no_data import check_tree

    (tmp_path / "dumps").mkdir()
    (tmp_path / "dumps" / "file.txt").write_text("content")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("dumps/" in v.lower() for v in violations)


def test_fails_on_odds_history_raw_directory(tmp_path):
    """Data guard fails on files under odds-history-raw/."""
    from check_no_data import check_tree

    (tmp_path / "odds-history-raw").mkdir()
    (tmp_path / "odds-history-raw" / "file.txt").write_text("content")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("odds-history-raw" in v.lower() for v in violations)


def test_passes_on_env_example(tmp_path):
    """Data guard passes on .env.example."""
    from check_no_data import check_tree

    (tmp_path / ".env.example").write_text("API_KEY=\n")

    violations = check_tree(tmp_path)
    assert violations == []


def test_fails_on_env_file(tmp_path):
    """Data guard fails on .env file."""
    from check_no_data import check_tree

    (tmp_path / ".env").write_text("API_KEY=secret123\n")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any(".env" in v for v in violations)


def test_fails_on_env_local(tmp_path):
    """Data guard fails on .env.local file."""
    from check_no_data import check_tree

    (tmp_path / ".env.local").write_text("API_KEY=secret123\n")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any(".env" in v for v in violations)


def test_fails_on_odds_api_key_secret(tmp_path):
    """Data guard fails on ODDS_API_KEY with hex value."""
    from check_no_data import check_tree

    fake_key = "a1b2c3d4" * 4
    (tmp_path / "config.py").write_text(f'ODDS_API_KEY = "{fake_key}"')

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("API key" in v for v in violations)
    assert all("a1b2c3d4" not in v for v in violations)


def test_fails_on_balldontlie_key_secret(tmp_path):
    """Data guard fails on BALLDONTLIE with hex value."""
    from check_no_data import check_tree

    fake_key = "12345678" * 4
    (tmp_path / "config.py").write_text(f'BALLDONTLIE_API_KEY = "{fake_key}"')

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("API key" in v for v in violations)
    assert all("12345678" not in v for v in violations)


def test_fails_on_aws_key(tmp_path):
    """Data guard fails on AWS access key."""
    from check_no_data import check_tree

    fake_aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
    (tmp_path / "aws.py").write_text(f'AWS_KEY = "{fake_aws_key}"')

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("AWS access key" in v for v in violations)
    assert all("IOSFODNN7EXAMPLE" not in v for v in violations)


def test_fails_on_postgres_dsn(tmp_path):
    """Data guard fails on PostgreSQL DSN with password."""
    from check_no_data import check_tree

    protocol = "postgresql"
    fake_dsn = f"{protocol}://user:pass123@localhost/db"
    (tmp_path / "db.py").write_text(f'DB_URL = "{fake_dsn}"')

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("PostgreSQL DSN" in v for v in violations)
    assert all("pass123" not in v for v in violations)


def test_fails_on_private_key(tmp_path):
    """Data guard fails on private key."""
    from check_no_data import check_tree

    key_header = "-----BEGIN PRIVATE KEY" + "-----"
    (tmp_path / "key.pem").write_text(f"{key_header}\nMIIE...\n")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("private key" in v.lower() for v in violations)


def test_multiple_violations(tmp_path):
    """Data guard reports multiple violations."""
    from check_no_data import check_tree

    (tmp_path / "data.csv").write_text("col1\n1")
    (tmp_path / ".env").write_text("KEY=value")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "file.txt").write_text("content")

    violations = check_tree(tmp_path)
    assert len(violations) >= 3
