from ghosttap.update import (
    parse_version,
    is_newer,
    latest_release,
    check_for_update,
    Release,
)


def test_parse_version_strips_v_prefix():
    assert parse_version("v0.1.0") == (0, 1, 0)
    assert parse_version("1.2") == (1, 2)


def test_parse_version_drops_suffix_and_junk():
    assert parse_version("2.0.0-beta") == (2, 0, 0)
    assert parse_version("garbage") == (0,)


def test_is_newer_compares_semantically():
    assert is_newer("v0.2.0", "0.1.0") is True
    assert is_newer("0.1.0", "0.1.0") is False
    assert is_newer("v0.1.0", "0.2.0") is False


def _fake(data):
    return lambda url, timeout=5.0: data


def test_latest_release_parses_tag_and_assets():
    data = {
        "tag_name": "v0.2.0",
        "html_url": "https://example/releases/v0.2.0",
        "assets": [
            {"name": "GhostTap-win.exe", "browser_download_url": "https://example/win.exe"},
            {"name": "GhostTap-mac.dmg", "browser_download_url": "https://example/mac.dmg"},
            {"name": "incomplete"},  # missing url -> skipped
        ],
    }
    rel = latest_release("owner/repo", fetch=_fake(data))
    assert isinstance(rel, Release)
    assert rel.tag == "v0.2.0"
    assert rel.version == (0, 2, 0)
    assert ("GhostTap-win.exe", "https://example/win.exe") in rel.assets
    assert len(rel.assets) == 2  # the incomplete asset is dropped


def test_check_for_update_returns_release_when_newer():
    data = {"tag_name": "v0.2.0", "html_url": "u", "assets": []}
    rel = check_for_update("0.1.0", "owner/repo", fetch=_fake(data))
    assert rel is not None and rel.tag == "v0.2.0"


def test_check_for_update_none_when_same_or_older():
    data = {"tag_name": "v0.1.0", "html_url": "u", "assets": []}
    assert check_for_update("0.1.0", "owner/repo", fetch=_fake(data)) is None


def test_check_for_update_swallows_fetch_errors():
    def boom(url, timeout=5.0):
        raise OSError("offline")

    assert check_for_update("0.1.0", "owner/repo", fetch=boom) is None


# ---- checksum sidecars ------------------------------------------------

def test_binary_assets_drops_the_checksum_sidecars():
    rel = Release(
        tag="v1.0.0",
        version=(1, 0, 0),
        url="https://example/rel",
        assets=[
            ("GhostTap-windows.exe.sha256", "https://example/win.exe.sha256"),
            ("GhostTap-windows.exe", "https://example/win.exe"),
            ("GhostTap-macos.zip.sha256", "https://example/mac.zip.sha256"),
            ("GhostTap-macos.zip", "https://example/mac.zip"),
        ],
    )
    assert rel.binary_assets() == [
        ("GhostTap-windows.exe", "https://example/win.exe"),
        ("GhostTap-macos.zip", "https://example/mac.zip"),
    ]
    # The sidecars are still on the release; they are just not downloads.
    assert len(rel.assets) == 4


def test_binary_assets_keeps_a_release_that_has_no_sidecars():
    rel = Release(
        tag="v1.0.0",
        version=(1, 0, 0),
        url="u",
        assets=[("GhostTap-windows.exe", "https://example/win.exe")],
    )
    assert rel.binary_assets() == rel.assets


def test_the_update_button_would_not_open_a_checksum_file():
    """The release page is the usual target, but when GitHub returns no
    html_url the updater falls back to an asset -- and a .sha256 published
    first would otherwise be the one it opened."""
    from ghosttap.panel import PanelWindow

    rel = Release(
        tag="v9.9.9",
        version=(9, 9, 9),
        url="",  # no release page, so the fallback is what gets used
        assets=[
            ("GhostTap-windows.exe.sha256", "https://example/win.exe.sha256"),
            ("GhostTap-windows.exe", "https://example/win.exe"),
        ],
    )
    builds = rel.binary_assets()
    target = rel.url or (builds[0][1] if builds else "")
    assert target == "https://example/win.exe"
    # And the panel must compute it the same way.
    import inspect

    source = inspect.getsource(PanelWindow._check_updates)
    assert "binary_assets()" in source
