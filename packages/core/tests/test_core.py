"""Basic tests for core package."""


def test_core_imports():
    """Test that core package can be imported."""
    import core

    assert core.__version__ == "0.1.0"
