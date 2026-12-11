"""The no-device path must be visible in the packaged build.

`packaging/build.py` passes `--windowed`, so the shipped app has no console: a
printed message goes nowhere and the app simply never appears. These tests pin
the behaviour that replaced the print -- a prompt, with Retry.
"""
import pytest

from ghosttap.adb import Device
from ghosttap.main import pick_device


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


def test_returns_the_first_authorized_serial():
    client = FakeClient([Device("ABC", "device"), Device("DEF", "device")])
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
