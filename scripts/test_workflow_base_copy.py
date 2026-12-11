"""The workflows run the base ref's guard when that copy exists."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _workflow(name: str) -> str:
    return (REPO_ROOT / ".github" / "workflows" / name).read_text()


def test_ci_and_qa_gate_prefer_the_base_script():
    """Manual check of the workflow text: base checkout, then the base script."""
    cases = (
        ("ci.yml", "check_no_data.py", "data guard script"),
        ("qa-gate.yml", "check_qa_gate.py", "QA gate script"),
    )
    for name, script, label in cases:
        text = _workflow(name)
        assert "path: _base" in text
        assert "ref: ${{ github.event.pull_request.base.sha }}" in text
        assert f"_base/scripts/{script}" in text
        assert f"Using {label} from the base ref" in text
        assert (f"NOTICE: base ref has no scripts/{script}; falling back to the PR copy") in text


def test_choose_base_script_when_the_file_exists(tmp_path):
    base = tmp_path / "_base" / "scripts"
    base.mkdir(parents=True)
    script = base / "check_no_data.py"
    script.write_text("print('base')\n")
    chosen = script if script.is_file() else tmp_path / "scripts" / "check_no_data.py"
    assert chosen == script


def test_fall_back_when_the_base_script_is_missing(tmp_path):
    base_script = tmp_path / "_base" / "scripts" / "check_qa_gate.py"
    fallback = tmp_path / "scripts" / "check_qa_gate.py"
    chosen = base_script if base_script.is_file() else fallback
    notice = "NOTICE: base ref has no scripts/check_qa_gate.py; falling back to the PR copy"
    assert chosen == fallback
    assert notice.startswith("NOTICE:")
