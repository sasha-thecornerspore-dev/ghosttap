import shlex

import pytest

from ghosttap.adb import AdbClient, AdbError, DumpUnavailable

HIER = "<?xml version='1.0'?><hierarchy rotation='0'></hierarchy>"


def make_client(monkeypatch, responder):
    """responder(args) -> stdout string; records calls in client._calls."""
    client = AdbClient("adb.exe", serial="XYZ")
    client._calls = []

    def fake_run(args, use_serial=True, timeout=None, merge_stderr=False):
        client._calls.append(args)
        return responder(args)

    monkeypatch.setattr(client, "_run", fake_run)
    return client


def test_dump_ui_returns_hierarchy(monkeypatch):
    def responder(args):
        return HIER if args[:2] == ["exec-out", "cat"] else "dumped"

    client = make_client(monkeypatch, responder)
    assert "<hierarchy" in client.dump_ui()
    # the stale file is removed first, then dump, then cat
    assert client._calls[0][:2] == ["shell", "rm"]
    assert client._calls[1][:3] == ["shell", "uiautomator", "dump"]
    assert client._calls[2][:2] == ["exec-out", "cat"]


def test_dump_ui_raises_when_empty(monkeypatch):
    client = make_client(
        monkeypatch,
        lambda args: "" if args[:2] == ["exec-out", "cat"] else "dumped",
    )
    with pytest.raises(DumpUnavailable):
        client.dump_ui()


def test_dump_ui_deletes_stale_file_before_dumping(monkeypatch):
    """The guard that matters: `uiautomator dump` exits 0 even when it fails and
    leaves the previous dump in place, so that file must not survive a failure."""
    client = make_client(
        monkeypatch,
        lambda args: HIER if args[:2] == ["exec-out", "cat"] else "dumped",
    )
    client.dump_ui()
    assert client._calls[0] == ["shell", "rm", "-f", client._DUMP_PATH]


def test_dump_ui_raises_on_idle_error_instead_of_reading_stale_file(monkeypatch):
    """`ERROR: could not get idle state.` arrives with exit code 0. It must not
    fall through to `cat`, which would return the previous screen and send every
    tap derived from it to the wrong coordinates."""

    def responder(args):
        if args[:3] == ["shell", "uiautomator", "dump"]:
            return "ERROR: could not get idle state."
        return HIER  # a stale dump still sitting on the device

    client = make_client(monkeypatch, responder)
    with pytest.raises(DumpUnavailable):
        client.dump_ui()
    assert not any(a[:2] == ["exec-out", "cat"] for a in client._calls)


def test_dump_ui_raises_on_null_root_error(monkeypatch):
    def responder(args):
        if args[:3] == ["shell", "uiautomator", "dump"]:
            return "ERROR: null root node returned by UiTestAutomationBridge."
        return HIER

    client = make_client(monkeypatch, responder)
    with pytest.raises(DumpUnavailable):
        client.dump_ui()


def test_dump_ui_raises_when_cat_finds_no_file(monkeypatch):
    """No file written means the dump never ran, whatever it printed."""

    def responder(args):
        if args[:2] == ["exec-out", "cat"]:
            raise AdbError("cat: No such file or directory")
        return "dumped"

    client = make_client(monkeypatch, responder)
    with pytest.raises(DumpUnavailable):
        client.dump_ui()


def test_dump_ui_survives_a_shell_that_refuses_rm(monkeypatch):
    def responder(args):
        if args[:2] == ["shell", "rm"]:
            raise AdbError("rm: Permission denied")
        return HIER if args[:2] == ["exec-out", "cat"] else "dumped"

    client = make_client(monkeypatch, responder)
    assert "<hierarchy" in client.dump_ui()


def test_tap_builds_input_tap(monkeypatch):
    client = make_client(monkeypatch, lambda args: "")
    client.tap(540, 1860)
    assert client._calls[-1] == ["shell", "input", "tap", "540", "1860"]


def test_swipe_builds_command(monkeypatch):
    client = make_client(monkeypatch, lambda args: "")
    client.swipe(10, 20, 30, 40, 150)
    assert client._calls[-1] == ["shell", "input", "swipe", "10", "20", "30", "40", "150"]


def test_input_text_quotes_spaces_for_the_remote_shell(monkeypatch):
    client = make_client(monkeypatch, lambda args: "")
    client.input_text("hello world")
    assert client._calls[-1] == ["shell", "input", "text", "'hello world'"]


def test_input_text_leaves_a_plain_pin_untouched(monkeypatch):
    client = make_client(monkeypatch, lambda args: "")
    client.input_text("1234")
    assert client._calls[-1] == ["shell", "input", "text", "1234"]


@pytest.mark.parametrize(
    "secret",
    ["pa$$word", "a&b", "x;rm -rf /", "a|b", "q<r>s", 'he said "hi"', "it's", "`id`",
     "$(id)", "a\\b", "~root", "a*b"],
)
def test_input_text_survives_shell_metacharacters(monkeypatch, secret):
    """The device re-parses `input text` through its own shell, so an unquoted
    argument lets it reinterpret these and mistype or truncate the password."""
    client = make_client(monkeypatch, lambda args: "")
    client.input_text(secret)
    sent = client._calls[-1][3]
    # The remote shell must hand `input` exactly `secret` back.
    assert shlex.split(sent) == [secret]
    # And it must actually be quoted. A round-trip alone is too weak: shlex does
    # not expand variables, so an unquoted `pa$$word` would pass the check above
    # while a real device shell still substituted the PID for `$$`.
    assert sent != secret, f"{secret!r} was sent unquoted"


def test_keyevent_builds_command(monkeypatch):
    client = make_client(monkeypatch, lambda args: "")
    client.keyevent(66)
    assert client._calls[-1] == ["shell", "input", "keyevent", "66"]


def test_wm_size_prefers_override(monkeypatch):
    out = "Physical size: 1080x2160\nOverride size: 720x1440\n"
    client = make_client(monkeypatch, lambda args: out)
    assert client.wm_size() == (720, 1440)


def test_wm_size_falls_back_to_physical(monkeypatch):
    client = make_client(monkeypatch, lambda args: "Physical size: 1080x2160\n")
    assert client.wm_size() == (1080, 2160)


def test_current_focus_extracts_line(monkeypatch):
    out = "  mCurrentFocus=Window{5b25622 u0 NotificationShade}\n"
    client = make_client(monkeypatch, lambda args: out)
    assert "NotificationShade" in client.current_focus()
