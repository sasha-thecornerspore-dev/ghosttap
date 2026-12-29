def test_package_imports():
    import ghosttap

    assert ghosttap.__version__


def test_the_version_is_the_same_in_both_places_that_carry_it():
    """pyproject.toml and __init__.py each state a version, and the updater
    compares the running one against the latest release tag. Drift makes
    GhostTap misreport which build it is, and pinning a literal here only
    meant editing this test at every release."""
    import tomllib
    from pathlib import Path

    import ghosttap

    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    declared = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
    assert ghosttap.__version__ == declared
