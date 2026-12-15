"""Swipe, long press, and wake/sleep.

The geometry assertions use a screen/canvas pair with an exact scale factor
(1000x2000 drawn at 500x1000, so f == 0.5). A ratio like 1080/450 is only
representable approximately, and `int()` of 1679.9999 is 1679 -- which would
make these tests fail on arithmetic rather than on behaviour.
"""

from __future__ import annotations

import pytest

from PySide6.QtWidgets import QApplication

from ghosttap.panel import PanelWindow
from ghosttap.panel_model import (
    LONG_PRESS_SEND_MS,
    MIN_SWIPE_MS,
    classify_gesture,
    to_device,
)

_app = QApplication.instance() or QApplication([])

SCREEN = (1000, 2000)
CANVAS = (500, 1000)

DUMP = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="" class="android.widget.FrameLayout" package="com.x"
        bounds="[0,0][1000,2000]" clickable="false" enabled="true">
    <node index="0" text="Emergency" class="android.widget.Button" package="com.x"
          resource-id="com.x:id/emergency" bounds="[100,200][300,400]"
          clickable="true" enabled="true" />
  </node>
</hierarchy>
"""


class FakeClient:
    def __init__(self):
        self.taps = []
        self.swipes = []
        self.keys = []
        self.woke = 0
        self.slept = 0
        self.dumps = 0

    def dump_ui(self):
        self.dumps += 1
        return DUMP

    def current_focus(self):
        return "mCurrentFocus=Window{a u0 Keyguard}"

    def tap(self, x, y):
        self.taps.append((x, y))

    def swipe(self, x1, y1, x2, y2, ms=200):
        self.swipes.append((x1, y1, x2, y2, ms))

    def keyevent(self, code):
        self.keys.append(code)

    def input_text(self, s):
        pass

    def wake(self):
        self.woke += 1

    def sleep(self):
        self.slept += 1


class Clock:
    """A clock the test winds by hand, so a hold is an exact duration."""

    def __init__(self, *times):
        self._times = list(times)

    def __call__(self):
        return self._times.pop(0) if self._times else 0.0


def _panel(client=None, held_s=0.01):
    client = client or FakeClient()
    panel = PanelWindow(client, screen=SCREEN, canvas=CANVAS, background=False)
    panel._clock = Clock(0.0, held_s)
    return panel, client


# ---- to_device --------------------------------------------------------

def test_to_device_inverts_the_drawing_scale():
    assert to_device((100, 200), SCREEN, CANVAS) == (200, 400)


def test_to_device_maps_the_origin_to_the_origin():
    assert to_device((0, 0), SCREEN, CANVAS) == (0, 0)


def test_to_device_clamps_a_press_in_the_letterbox_margin():
    # A square phone drawn on a tall canvas leaves dead space below it; a press
    # there would otherwise scale to a y beyond the bottom of the display.
    square = (1000, 1000)
    x, y = to_device((250, 999), square, CANVAS)
    assert (x, y) == (500, 999)


def test_to_device_survives_an_unknown_screen_size():
    # Before the first successful dump the screen size can be (0, 0); there is
    # nothing to clamp against, and it must not divide by zero either.
    assert to_device((10, 20), (0, 0), CANVAS) == (10, 20)


# ---- classify_gesture -------------------------------------------------

def test_a_still_short_press_is_a_tap():
    g = classify_gesture((100, 200), (100, 200), 40, SCREEN, CANVAS)
    assert g.kind == "tap"


def test_a_small_wobble_is_still_a_tap():
    g = classify_gesture((100, 200), (108, 195), 40, SCREEN, CANVAS)
    assert g.kind == "tap"


def test_a_still_long_press_is_a_long_press():
    g = classify_gesture((100, 200), (100, 200), 700, SCREEN, CANVAS)
    assert g.kind == "long_press"
    # Sent as a zero-length swipe: start and end coincide.
    assert g.start == g.end == (200, 400)
    assert g.ms == 700


def test_a_long_press_is_held_long_enough_for_the_device_to_notice():
    g = classify_gesture((100, 200), (100, 200), 510, SCREEN, CANVAS)
    assert g.ms == LONG_PRESS_SEND_MS


def test_just_under_the_threshold_is_a_tap_not_a_long_press():
    g = classify_gesture((100, 200), (100, 200), 499, SCREEN, CANVAS)
    assert g.kind == "tap"


def test_a_drag_is_a_swipe_in_device_coordinates():
    g = classify_gesture((250, 800), (250, 200), 300, SCREEN, CANVAS)
    assert g.kind == "swipe"
    assert g.start == (500, 1600)
    assert g.end == (500, 400)
    assert g.ms == 300


def test_a_long_drag_beats_a_long_hold():
    # Dragging slowly is still a drag, not a long press.
    g = classify_gesture((250, 800), (250, 200), 900, SCREEN, CANVAS)
    assert g.kind == "swipe"


def test_a_flick_is_given_a_duration_the_device_will_accept():
    g = classify_gesture((250, 800), (250, 200), 0, SCREEN, CANVAS)
    assert g.ms == MIN_SWIPE_MS


def test_distance_is_judged_on_the_canvas_not_the_device():
    # 20 canvas pixels is 40 device pixels here. Judged in device pixels
    # against the same slop, this wobble would read as a swipe.
    g = classify_gesture((100, 200), (100, 220), 40, SCREEN, CANVAS)
    assert g.kind == "swipe"
    g2 = classify_gesture((100, 200), (100, 210), 40, SCREEN, CANVAS)
    assert g2.kind == "tap"


# ---- the panel --------------------------------------------------------

def test_a_tap_on_a_button_taps_its_centre_on_the_device():
    panel, client = _panel()
    panel.refresh()
    panel.handle_press(100, 150)      # inside the button's scaled rect
    panel.handle_release(100, 150)
    assert client.taps == [(200, 300)]
    assert client.swipes == []


def test_a_drag_becomes_a_swipe():
    panel, client = _panel(held_s=0.3)
    panel.refresh()
    panel.handle_press(250, 800)
    panel.handle_release(250, 200)
    assert client.swipes == [(500, 1600, 500, 400, 300)]
    assert client.taps == []


def test_a_swipe_works_where_no_button_was_mapped():
    # The whole point on a locked screen: scrolling needs no element under it.
    panel, client = _panel(held_s=0.2)
    panel.refresh()
    panel.handle_press(400, 900)      # outside the single button
    panel.handle_release(400, 300)
    assert client.swipes == [(800, 1800, 800, 600, 200)]


def test_a_hold_becomes_a_long_press():
    panel, client = _panel(held_s=0.7)
    panel.refresh()
    panel.handle_press(100, 150)
    panel.handle_release(100, 150)
    assert client.swipes == [(200, 300, 200, 300, 700)]
    assert client.taps == []


def test_a_tap_on_empty_canvas_sends_nothing():
    panel, client = _panel()
    panel.refresh()
    panel.handle_press(400, 900)
    panel.handle_release(400, 900)
    assert client.taps == []
    assert client.swipes == []


def test_a_release_without_a_press_is_ignored():
    # Guessing where a half-seen drag began could swipe anywhere.
    panel, client = _panel()
    panel.refresh()
    panel.handle_release(250, 200)
    assert client.swipes == []
    assert client.taps == []


def test_a_gesture_is_dropped_while_another_action_is_in_flight():
    panel, client = _panel(held_s=0.3)
    panel.refresh()
    panel._busy = True
    panel.handle_press(250, 800)
    panel.handle_release(250, 200)
    assert client.swipes == []


def test_the_status_line_names_where_a_swipe_went():
    # On a screen you cannot see, the coordinates are the only confirmation.
    panel, client = _panel(held_s=0.3)
    panel.refresh()
    panel.handle_press(250, 800)
    panel.handle_release(250, 200)
    # _safe re-reads the screen afterwards, so capture the note as it is set.
    notes = []
    panel._clock = Clock(0.0, 0.3)
    panel._busy = False
    original = panel.status.setText
    panel.status.setText = lambda s: (notes.append(s), original(s))[1]
    panel.handle_press(250, 800)
    panel.handle_release(250, 200)
    assert any("500,1600" in n and "500,400" in n for n in notes)


def test_a_swipe_re_reads_the_screen_afterwards():
    panel, client = _panel(held_s=0.3)
    panel.refresh()
    before = client.dumps
    panel.handle_press(250, 800)
    panel.handle_release(250, 200)
    assert client.dumps > before


def test_wake_and_sleep_reach_the_device():
    panel, client = _panel()
    panel._wake()
    assert client.woke == 1
    panel._sleep()
    assert client.slept == 1


def test_wake_does_not_hardcode_a_keycode_in_the_panel():
    # The keycode belongs to AdbClient.wake; the panel should not restate it.
    panel, client = _panel()
    panel._wake()
    assert client.keys == []
