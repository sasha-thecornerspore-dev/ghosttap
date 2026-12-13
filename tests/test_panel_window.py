import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ghosttap.panel import PanelWindow  # noqa: E402
from ghosttap.panel_model import DrawButton  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "sample_dump.xml"

_app = QApplication.instance() or QApplication([])


class FakeClient:
    def __init__(self, xml):
        self._xml = xml
        self.taps = []
        self.keyevents = []
        self.input_texts = []

    def dump_ui(self):
        return self._xml

    def wm_size(self):
        return (1080, 2160)

    def current_focus(self):
        return "mCurrentFocus=Window{demo}"

    def tap(self, x, y):
        self.taps.append((x, y))

    def keyevent(self, code):
        self.keyevents.append(code)

    def input_text(self, s):
        self.input_texts.append(s)


def _panel(client, **kw):
    """A panel whose adb calls run inline, so assertions can follow the call.

    Production uses background=True (a pool thread); the threading behaviour
    itself is covered separately below.
    """
    kw.setdefault("screen", (1080, 2160))
    kw.setdefault("canvas", (540, 1080))
    return PanelWindow(client, background=False, **kw)


def _win(client):
    win = _panel(client)
    win._confirm = lambda preview, target: True  # never open a real dialog in tests
    return win


def _pump_until(predicate, timeout=5.0):
    """Run the Qt event loop until `predicate` holds, so queued signals from
    worker threads get delivered."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _app.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    return False


def test_refresh_populates_buttons():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _panel(client)
    win.refresh()
    assert len(win.buttons) == 4
    labels = {b.label for b in win.buttons}
    assert "Sign in" in labels


def test_refresh_handles_unavailable_dump():
    from ghosttap.adb import DumpUnavailable

    class Blocked(FakeClient):
        def dump_ui(self):
            raise DumpUnavailable("locked")

    win = _panel(Blocked(""))
    win.refresh()
    assert win.buttons == []
    assert "no map" in win.status.text()


def test_handle_click_selects_deepest():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _panel(client)
    win.buttons = [
        DrawButton(label="container", rect=(0, 0, 400, 400), tap=(200, 200)),
        DrawButton(label="child", rect=(10, 10, 60, 60), tap=(35, 35)),
    ]

    win.handle_click(35, 35)

    assert client.taps == [(35, 35)]


def test_refresh_survives_adb_error():
    from ghosttap.adb import AdbError

    class Erroring(FakeClient):
        def dump_ui(self):
            raise AdbError("adb shell uiautomator dump failed: device offline")

    win = _panel(Erroring(""))

    win.refresh()  # must not raise

    assert win.buttons == []
    assert win.status.text().startswith("Error")


def test_type_injects_text_without_pressing_enter():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _win(client)
    win._text.setText("1234")

    win._type_text()

    assert client.input_texts == ["1234"]  # text was injected
    assert client.keyevents == []           # but Enter was NOT sent
    assert win._text.text() == ""           # box cleared after typing


def test_type_is_cancelled_when_not_confirmed():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _win(client)
    win._confirm = lambda preview, target: False
    win._text.setText("1234")

    win._type_text()

    assert client.input_texts == []  # nothing typed when the user declines
    assert client.keyevents == []


def test_type_failure_does_not_leak_secret():
    from ghosttap.adb import AdbError

    class FailingInput(FakeClient):
        def input_text(self, s):
            # Mirrors AdbClient._run, which embeds the raw command (including
            # the typed secret) into the exception message on a non-zero exit.
            raise AdbError(f"adb shell input text {s} failed: some device error")

    client = FailingInput(FIXTURE.read_text(encoding="utf-8"))
    win = _win(client)
    win._text.setText("1234")

    win._type_text()

    assert "1234" not in win.status.text()
    assert client.keyevents == []


def test_press_enter_sends_enter_keyevent():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _win(client)

    win._press_enter()

    assert client.keyevents == [66]


def test_refresh_sets_target_from_focused_password_field():
    # The fixture has a focused password EditText (content-desc "Password").
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _win(client)

    win.refresh()

    assert win._target_label == "Password"
    assert win._target_is_password is True


def test_update_banner_shown_when_update_passed():
    from ghosttap.update import Release

    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    rel = Release(tag="v9.9.9", version=(9, 9, 9), url="https://example/rel", assets=[])
    win = _panel(client, update=rel)

    assert "v9.9.9" in win.update_banner.text()


def test_check_updates_reports_up_to_date():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _win(client)
    win._update_check = lambda: None

    win._check_updates()

    assert "Up to date" in win.status.text()


# --- threading -------------------------------------------------------------
# Every adb call used to run on the GUI thread, and _safe() re-dumped after
# each one, so a tap froze the window for the length of a dump (0.5-3s, up to
# ~10s when uiautomator fights for idle) with no feedback. It read as a hang.


class SlowClient(FakeClient):
    def __init__(self, xml, delay=0.3):
        super().__init__(xml)
        self.delay = delay
        self.dump_thread = None

    def dump_ui(self):
        self.dump_thread = threading.get_ident()
        time.sleep(self.delay)
        return self._xml


def test_refresh_returns_before_a_slow_dump_finishes():
    """The regression that mattered: refresh() must not block the GUI thread."""
    client = SlowClient(FIXTURE.read_text(encoding="utf-8"), delay=0.4)
    win = PanelWindow(client, screen=(1080, 2160), canvas=(540, 1080))

    started = time.monotonic()
    win.refresh()
    returned_after = time.monotonic() - started

    assert returned_after < 0.2, f"refresh() blocked for {returned_after:.2f}s"
    assert win.buttons == []  # nothing yet -- the dump is still running
    assert "Reading" in win.status.text()

    assert _pump_until(lambda: len(win.buttons) == 4), "buttons never arrived"
    assert "elements" in win.status.text()


def test_dump_runs_on_a_worker_thread_and_results_land_on_the_gui_thread():
    client = SlowClient(FIXTURE.read_text(encoding="utf-8"), delay=0.05)
    win = PanelWindow(client, screen=(1080, 2160), canvas=(540, 1080))
    gui_thread = threading.get_ident()

    win.refresh()
    assert _pump_until(lambda: len(win.buttons) == 4)

    assert client.dump_thread is not None
    assert client.dump_thread != gui_thread, "dump ran on the GUI thread"


def test_overlapping_refreshes_are_dropped():
    """A second dump while one is in flight would queue 10s of work behind the
    first and could apply an older screen after a newer one."""
    client = SlowClient(FIXTURE.read_text(encoding="utf-8"), delay=0.2)
    win = PanelWindow(client, screen=(1080, 2160), canvas=(540, 1080))

    win.refresh()
    win.refresh()
    win.refresh()

    assert _pump_until(lambda: not win._busy and len(win.buttons) == 4)
    assert win.buttons  # the first one still completed normally


def test_background_errors_reach_the_status_line():
    from ghosttap.adb import DumpUnavailable

    class SlowBlocked(SlowClient):
        def dump_ui(self):
            time.sleep(self.delay)
            raise DumpUnavailable("locked")

    win = PanelWindow(SlowBlocked("", delay=0.05), screen=(1080, 2160), canvas=(540, 1080))
    win.refresh()

    assert _pump_until(lambda: "no map" in win.status.text())
    assert win.buttons == []
    assert win._busy is False


def test_a_tap_re_reads_the_screen_afterwards():
    client = SlowClient(FIXTURE.read_text(encoding="utf-8"), delay=0.05)
    win = PanelWindow(client, screen=(1080, 2160), canvas=(540, 1080))
    win.buttons = [DrawButton(label="x", rect=(0, 0, 100, 100), tap=(50, 50))]

    win.handle_click(50, 50)

    assert _pump_until(lambda: client.taps == [(50, 50)] and len(win.buttons) == 4)
    assert win._busy is False
