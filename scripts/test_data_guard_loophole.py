"""Tests for data guard loophole fix - test files should not be exempted."""


def test_csv_in_tests_directory_blocked(tmp_path):
    """Data guard blocks CSV files even in tests/ directory."""
    from check_no_data import check_tree

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "data.csv").write_text("col1,col2\n1,2")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("data.csv" in v and "csv" in v.lower() for v in violations)


def test_large_json_in_tests_directory_blocked(tmp_path):
    """Data guard blocks large JSON files in tests/ directory."""
    from check_no_data import check_tree

    (tmp_path / "tests").mkdir()
    large_json = '{"data": "' + ("x" * 25000) + '"}'
    (tmp_path / "tests" / "large.json").write_text(large_json)

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("large.json" in v and ("20" in v or "size" in v.lower()) for v in violations)


def test_small_json_in_synthetic_fixtures_allowed(tmp_path):
    """Data guard allows small JSON in tests/fixtures/synthetic/."""
    from check_no_data import check_tree

    fixtures = tmp_path / "tests" / "fixtures" / "synthetic"
    fixtures.mkdir(parents=True)
    (fixtures / "small.json").write_text('{"test": "data"}')

    violations = check_tree(tmp_path)
    assert violations == []


def test_small_txt_in_synthetic_fixtures_allowed(tmp_path):
    """Data guard allows small .txt in tests/fixtures/synthetic/."""
    from check_no_data import check_tree

    fixtures = tmp_path / "tests" / "fixtures" / "synthetic"
    fixtures.mkdir(parents=True)
    (fixtures / "sample.txt").write_text("test data")

    violations = check_tree(tmp_path)
    assert violations == []


def test_small_md_in_synthetic_fixtures_allowed(tmp_path):
    """Data guard allows small .md in tests/fixtures/synthetic/."""
    from check_no_data import check_tree

    fixtures = tmp_path / "tests" / "fixtures" / "synthetic"
    fixtures.mkdir(parents=True)
    (fixtures / "readme.md").write_text("# Test")

    violations = check_tree(tmp_path)
    assert violations == []


def test_csv_in_synthetic_fixtures_blocked(tmp_path):
    """Data guard blocks CSV even in tests/fixtures/synthetic/."""
    from check_no_data import check_tree

    fixtures = tmp_path / "tests" / "fixtures" / "synthetic"
    fixtures.mkdir(parents=True)
    (fixtures / "data.csv").write_text("col1,col2\n1,2")

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("csv" in v.lower() for v in violations)


def test_large_json_in_synthetic_fixtures_blocked(tmp_path):
    """Data guard blocks large JSON even in tests/fixtures/synthetic/."""
    from check_no_data import check_tree

    fixtures = tmp_path / "tests" / "fixtures" / "synthetic"
    fixtures.mkdir(parents=True)
    large_json = '{"data": "' + ("x" * 25000) + '"}'
    (fixtures / "large.json").write_text(large_json)

    violations = check_tree(tmp_path)
    assert len(violations) > 0
    assert any("large.json" in v for v in violations)
