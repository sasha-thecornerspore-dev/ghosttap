"""Manual layouts: the fallback for a screen uiautomator will not map.

profiles.py could already store these and panel_model could already turn one
into buttons, but nothing connected the two, so the status line told people to
"use a manual layout" with no way to do it. These cover the wiring.
"""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ghosttap.adb import DumpUnavailable  # noqa: E402
from ghosttap.panel import PanelWindow  # noqa: E402
from ghosttap.panel_model import buttons_from_layout  # noqa: E402
from ghosttap.profiles import (  # noqa: E402
    DeviceProfile,
    LayoutButton,
    ManualLayout,
    ProfileStore,
    load_store,
    save_store,
)

FIXTURE = Path(__file__).parent / "fixtures" / "sample_dump.xml"

_app = QApplication.instance() or QApplication([])


class FakeClient:
    def __init__(self, xml):
        self._xml = xml
        self.dumps = 0
        self.taps = []
        self.keyevents = []
        self.input_texts = []

    def dump_ui(self):
        self.dumps += 1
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


class BlockedClient(FakeClient):
    """A phone whose lock screen refuses to dump - the real use case."""

    def dump_ui(self):
        self.dumps += 1
        raise DumpUnavailable("uiautomator refused this screen")


def _keypad() -> ManualLayout:
    return ManualLayout(
        name="keypad",
        buttons=[
            LayoutButton(label="1", bounds=(0, 1000, 360, 1200)),
            LayoutButton(label="2", bounds=(360, 1000, 720, 1200)),
            LayoutButton(label="Back", bounds=(0, 2000, 200, 2160), action="key", value="4"),
            LayoutButton(label="PIN", bounds=(200, 2000, 400, 2160), action="text", value="1234"),
        ],
    )


def _panel(client, profile=None, saved=None, **kw):
    kw.setdefault("screen", (1080, 2160))
    kw.setdefault("canvas", (540, 1080))
    return PanelWindow(
        client, background=False, profile=profile, on_profile_saved=saved, **kw
    )


# --- model ----------------------------------------------------------------


def test_layout_action_survives_into_the_drawn_button():
    buttons = buttons_from_layout(_keypad(), (1080, 2160), (540, 1080))
    by_label = {b.label: b for b in buttons}
    assert by_label["1"].action == "tap"
    assert by_label["Back"].action == "key" and by_label["Back"].value == "4"
    assert by_label["PIN"].action == "text" and by_label["PIN"].value == "1234"


def test_layout_bounds_are_scaled_but_taps_stay_in_device_coordinates():
    buttons = buttons_from_layout(_keypad(), (1080, 2160), (540, 1080))
    one = next(b for b in buttons if b.label == "1")
    assert one.rect == (0, 500, 180, 600)   # half scale, for drawing
    assert one.tap == (180, 1100)           # device coordinates, for adb


def test_action_and_value_round_trip_through_the_profile_file(tmp_path):
    store = ProfileStore()
    store.get_or_create("SERIAL1").manual_layouts["keypad"] = _keypad()
    path = tmp_path / "profiles.json"
    save_store(store, path)

    back = load_store(path).profiles["SERIAL1"].manual_layouts["keypad"]
    sent = {b.label: (b.action, b.value, b.bounds) for b in back.buttons}
    assert sent["Back"] == ("key", "4", (0, 2000, 200, 2160))
    assert sent["PIN"] == ("text", "1234", (200, 2000, 400, 2160))


# --- choosing a layout -----------------------------------------------------


def test_layouts_are_listed_after_live():
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(FakeClient(FIXTURE.read_text(encoding="utf-8")), profile)
    items = [win._layout_box.itemText(i) for i in range(win._layout_box.count())]
    assert items == [PanelWindow.LIVE, "keypad"]
    assert win._manual is None  # live by default


def test_a_layout_works_on_a_screen_that_refuses_to_dump():
    client = BlockedClient("")
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(client, profile)

    win.refresh()                 # live: fails, as the lock screen does
    assert win.buttons == []
    dumps_before = client.dumps

    win._layout_box.setCurrentIndex(1)   # pick "keypad"

    assert len(win.buttons) == 4
    # And it must not have gone back to the device: the dump is what is broken,
    # and retrying it costs up to ten seconds of waiting for idle.
    assert client.dumps == dumps_before
    assert "keypad" in win.status.text()


def test_refreshing_while_a_layout_is_active_does_not_dump():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(client, profile)
    win._layout_box.setCurrentIndex(1)
    dumps_before = client.dumps

    win.refresh()

    assert client.dumps == dumps_before
    assert len(win.buttons) == 4


def test_switching_back_to_live_reads_the_device_again():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(client, profile)
    win._layout_box.setCurrentIndex(1)

    win._layout_box.setCurrentIndex(0)

    assert win._manual is None
    assert len(win.buttons) == 4          # the fixture's own four nodes
    assert "elements" in win.status.text()


def test_a_missing_layout_reports_instead_of_drawing_stale_buttons():
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(FakeClient(FIXTURE.read_text(encoding="utf-8")), profile)
    win._layout_box.setCurrentIndex(1)
    del profile.manual_layouts["keypad"]

    win.refresh()

    assert win.buttons == []
    assert "No manual layout" in win.status.text()


# --- acting through a layout ----------------------------------------------


def _click(win, label):
    btn = next(b for b in win.buttons if b.label == label)
    left, top, right, bottom = btn.rect
    win.handle_click((left + right) // 2, (top + bottom) // 2)


def test_a_layout_key_button_sends_a_keyevent_not_a_tap():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(client, profile)
    win._layout_box.setCurrentIndex(1)

    _click(win, "Back")

    assert client.keyevents == [4]
    assert client.taps == []


def test_a_layout_tap_button_taps_device_coordinates():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(client, profile)
    win._layout_box.setCurrentIndex(1)

    _click(win, "2")

    assert client.taps == [(540, 1100)]
    assert client.keyevents == []


def test_a_layout_text_button_injects_its_text():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S", manual_layouts={"keypad": _keypad()})
    win = _panel(client, profile)
    win._layout_box.setCurrentIndex(1)

    _click(win, "PIN")

    assert client.input_texts == ["1234"]


def test_a_bad_keycode_is_reported_and_sends_nothing():
    broken = ManualLayout(
        name="broken",
        buttons=[LayoutButton(label="Oops", bounds=(0, 0, 100, 100), action="key", value="BACK")],
    )
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _panel(client, DeviceProfile(serial="S", manual_layouts={"broken": broken}))
    win._layout_box.setCurrentIndex(1)

    _click(win, "Oops")

    assert client.keyevents == [] and client.taps == []
    assert "bad keycode" in win.status.text()


# --- capturing a layout ----------------------------------------------------


def test_saving_a_live_screen_stores_device_bounds_and_persists():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S")
    saves = []
    win = _panel(client, profile, saved=lambda: saves.append(1))
    win._ask_name = lambda: "lockscreen"
    win.refresh()

    win._save_current_as_layout()

    layout = profile.manual_layouts["lockscreen"]
    assert len(layout.buttons) == 4
    assert saves == [1]
    # Device bounds, not the canvas-scaled rect. Saving the scaled rect would
    # squeeze every later tap into one corner of the screen.
    assert max(b.bounds[3] for b in layout.buttons) > 1080
    assert profile.screen == (1080, 2160)
    assert "lockscreen" in win.status.text()


def test_a_saved_layout_joins_the_list_immediately():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S")
    win = _panel(client, profile)
    win._ask_name = lambda: "lockscreen"
    win.refresh()

    win._save_current_as_layout()

    items = [win._layout_box.itemText(i) for i in range(win._layout_box.count())]
    assert items == [PanelWindow.LIVE, "lockscreen"]


def test_saving_is_cancelled_when_no_name_is_given():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    profile = DeviceProfile(serial="S")
    saves = []
    win = _panel(client, profile, saved=lambda: saves.append(1))
    win._ask_name = lambda: ""
    win.refresh()

    win._save_current_as_layout()

    assert profile.manual_layouts == {}
    assert saves == []


def test_saving_before_any_live_screen_says_so():
    profile = DeviceProfile(serial="S")
    win = _panel(BlockedClient(""), profile)
    win._ask_name = lambda: "whatever"

    win.refresh()               # fails, so there are no nodes to freeze
    win._save_current_as_layout()

    assert profile.manual_layouts == {}
    assert "read a live screen first" in win.status.text()


def test_the_window_still_works_without_a_profile():
    client = FakeClient(FIXTURE.read_text(encoding="utf-8"))
    win = _panel(client, profile=None)
    win._ask_name = lambda: "nope"
    win.refresh()

    win._save_current_as_layout()

    assert [win._layout_box.itemText(i) for i in range(win._layout_box.count())] == [
        PanelWindow.LIVE
    ]
    assert "nowhere to save" in win.status.text()


# --- the size a layout is replayed at -------------------------------------


def test_an_undumpable_screen_draws_the_layout_at_its_recorded_size():
    """The case manual layouts exist for. Nothing dumps, so the live size is
    never learned and stays (0, 0) -- which scale_factor reads as 1:1, drawing
    a 1080-wide keypad straight off the edge of a 540-wide canvas."""
    profile = DeviceProfile(serial="ABC", screen=(1080, 2160))
    profile.manual_layouts["keypad"] = _keypad()
    panel = _panel(BlockedClient(""), profile=profile, screen=(0, 0))

    panel._apply_manual_layout("keypad")

    expected = buttons_from_layout(_keypad(), (1080, 2160), (540, 1080))
    assert [b.rect for b in panel.buttons] == [b.rect for b in expected]
    assert panel.screen == (1080, 2160)


def test_the_recorded_size_is_adopted_so_gestures_map_through_it():
    """self.screen is what an on-canvas swipe inverts through, so borrowing the
    recorded size only for the drawing would still map gestures 1:1."""
    profile = DeviceProfile(serial="ABC", screen=(1080, 2160))
    profile.manual_layouts["keypad"] = _keypad()
    panel = _panel(BlockedClient(""), profile=profile, screen=(0, 0))

    panel._apply_manual_layout("keypad")

    assert panel.screen == (1080, 2160)


def test_a_live_screen_size_wins_over_the_recorded_one():
    """A size read from a real dump is current; the profile's is a memory."""
    profile = DeviceProfile(serial="ABC", screen=(1080, 2160))
    profile.manual_layouts["keypad"] = _keypad()
    panel = _panel(FakeClient(FIXTURE.read_text()), profile=profile, screen=(1440, 2880))

    panel._apply_manual_layout("keypad")

    assert panel.screen == (1440, 2880)


def test_taps_are_sent_as_recorded_whatever_the_screen_size_says():
    """A layout's coordinates are device coordinates. Scaling only moves the
    rectangle that is drawn, so a size disagreement must never move a tap."""
    profile = DeviceProfile(serial="ABC", screen=(1080, 2160))
    profile.manual_layouts["keypad"] = _keypad()
    centre = (180, 1100)  # middle of the "1" key at (0, 1000)-(360, 1200)

    for screen in [(0, 0), (1080, 2160), (1440, 2880)]:
        panel = _panel(BlockedClient(""), profile=profile, screen=screen)
        panel._apply_manual_layout("keypad")
        assert {b.label: b for b in panel.buttons}["1"].tap == centre


def test_the_status_line_admits_when_no_size_is_known_at_all():
    """Neither the device nor the profile knows: 0x0 would read as a measured
    size, and the drawn positions genuinely cannot be trusted."""
    profile = DeviceProfile(serial="ABC")  # screen left at (0, 0)
    profile.manual_layouts["keypad"] = _keypad()
    panel = _panel(BlockedClient(""), profile=profile, screen=(0, 0))

    panel._apply_manual_layout("keypad")

    assert "size unknown" in panel.status.text()
    assert "0x0" not in panel.status.text()
