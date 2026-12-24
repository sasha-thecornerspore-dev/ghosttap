"""The no-device path must be visible in the packaged build.

`packaging/build.py` passes `--windowed`, so the shipped app has no console: a
printed message goes nowhere and the app simply never appears. These tests pin
the behaviour that replaced the print -- a prompt, with Retry.
"""
import pytest

from ghosttap.adb import AdbClient, Device
from ghosttap.main import device_label, pick_device


class FakeClient:
    """Yields a different `adb devices` result per call, so Retry can be tested."""

    adb_path = "adb.exe"

    def __init__(self, *results):
        self._results = list(results)
        self.calls = 0

    def devices(self):
        self.calls += 1
        result = self._results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def test_returns_the_only_authorized_serial():
    """One ready phone is the answer and no dialog appears. Two is a question --
    see test_two_authorized_devices_ask_which_one."""
    client = FakeClient([Device("ABC", "device"), Device("DEF", "unauthorized")])
    assert pick_device(client, ask=lambda detail: False) == "ABC"
    assert client.calls == 1


def test_skips_unauthorized_and_offline_devices():
    client = FakeClient(
        [Device("ABC", "unauthorized"), Device("DEF", "offline"), Device("GHI", "device")]
    )
    assert pick_device(client, ask=lambda detail: False) == "GHI"


def test_asks_rather_than_printing_when_nothing_is_authorized():
    asked = []
    client = FakeClient([Device("ABC", "unauthorized")])
    assert pick_device(client, ask=lambda detail: asked.append(detail) or False) is None
    assert len(asked) == 1
    assert "USB debugging" in asked[0]
    # the dialog names what adb actually sees, which is the whole diagnosis
    assert "ABC (unauthorized)" in asked[0]


def test_retry_picks_up_a_device_plugged_in_afterwards():
    client = FakeClient([], [Device("ABC", "device")])
    answers = iter([True])
    assert pick_device(client, ask=lambda detail: next(answers)) == "ABC"
    assert client.calls == 2


def test_cancel_gives_up():
    client = FakeClient([], [], [])
    assert pick_device(client, ask=lambda detail: False) is None
    assert client.calls == 1


def test_reports_a_missing_adb_instead_of_crashing():
    """The other silent failure: adb absent or not executable used to raise a
    traceback into a build with no console."""
    asked = []
    client = FakeClient(FileNotFoundError("adb.exe not found"))
    assert pick_device(client, ask=lambda detail: asked.append(detail) or False) is None
    assert "Could not run adb" in asked[0]
    assert "adb.exe" in asked[0]


@pytest.mark.parametrize("state", ["unauthorized", "offline", "bootloader"])
def test_no_state_other_than_device_is_accepted(state):
    client = FakeClient([Device("ABC", state)])
    assert pick_device(client, ask=lambda detail: False) is None


class LabelClient:
    """Answers getprop per serial, so device_label can be tested without a phone."""

    adb_path = "adb.exe"

    def __init__(self, models=None, serial=None):
        self._models = models or {}
        self.serial = serial
        self.asked = []

    def for_serial(self, serial):
        return LabelClient(self._models, serial=serial)

    def getprop(self, name):
        self.asked.append((self.serial, name))
        try:
            return self._models[self.serial]
        except KeyError:
            raise RuntimeError("device offline")

    def devices(self):  # pragma: no cover - only pick_device paths use this
        raise AssertionError("not used")


def test_one_authorized_device_is_not_a_question():
    """A single phone is the answer. Asking would be a dialog with one item."""
    client = FakeClient([Device("ABC", "device"), Device("DEF", "unauthorized")])
    chosen = []
    serial = pick_device(
        client,
        ask=lambda detail: False,
        choose=lambda c, devices: chosen.append(devices) or "DEF",
    )
    assert serial == "ABC"
    assert chosen == []


def test_two_authorized_devices_ask_which_one():
    """Taking the first would be a coin flip the user cannot see the result of."""
    client = FakeClient([Device("ABC", "device"), Device("DEF", "device")])
    offered = []

    def choose(c, devices):
        offered.extend(d.serial for d in devices)
        return "DEF"

    assert pick_device(client, ask=lambda detail: False, choose=choose) == "DEF"
    assert offered == ["ABC", "DEF"]


def test_the_choice_only_offers_authorized_devices():
    client = FakeClient(
        [
            Device("ABC", "device"),
            Device("DEF", "unauthorized"),
            Device("GHI", "device"),
            Device("JKL", "offline"),
        ]
    )
    offered = []
    pick_device(
        client,
        ask=lambda detail: False,
        choose=lambda c, devices: offered.extend(d.serial for d in devices),
    )
    assert offered == ["ABC", "GHI"]


def test_cancelling_the_choice_does_not_fall_back_to_the_first():
    """Cancel means no, not "then use the other one" -- the whole point of
    asking is that the wrong phone is the one you cannot see."""
    client = FakeClient([Device("ABC", "device"), Device("DEF", "device")])
    assert pick_device(client, ask=lambda detail: False, choose=lambda c, d: None) is None
    # and it does not loop back round to re-read `adb devices`
    assert client.calls == 1


def test_device_label_prefers_the_model_name():
    client = LabelClient({"ABC": "Pixel 7"})
    assert device_label(client, "ABC") == "Pixel 7 (ABC)"


def test_device_label_falls_back_to_the_serial_when_the_phone_is_silent():
    """A phone that will not answer getprop is still perfectly drivable."""
    assert device_label(LabelClient(), "ABC") == "ABC"


def test_device_label_reads_the_serial_it_was_asked_about():
    client = LabelClient({"ABC": "Pixel 7", "DEF": "Galaxy S21"})
    assert device_label(client, "DEF") == "Galaxy S21 (DEF)"


def test_labelling_one_device_does_not_select_it():
    """for_serial exists so the picker can read every phone without pointing
    the live client at one of them mid-loop."""
    client = AdbClient("adb.exe", serial="ABC")
    other = client.for_serial("DEF")
    assert other.serial == "DEF"
    assert other.adb_path == "adb.exe"
    assert client.serial == "ABC"
