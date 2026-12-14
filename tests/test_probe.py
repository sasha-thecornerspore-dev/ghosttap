"""`ghosttap --probe` - the compatibility report.

The report is written to be pasted into a public issue, so the test that
matters most here is the one asserting no on-screen text escapes into it.
"""

import json

import pytest

from ghosttap.adb import Device, DumpUnavailable
from ghosttap.probe import (
    FAIL,
    PARTIAL,
    PASS,
    device_id,
    format_report,
    keyguard_state,
    probe_cli,
    run_probe,
)

# Deliberately loaded with things that must never reach the report.
SECRET_TEXT = "Message from Jane: meet at 7"
OWNER_DESC = "Owner: Jane Q. Doe"

LOCKED_DUMP = f"""<?xml version='1.0' encoding='UTF-8'?>
<hierarchy rotation="0">
  <node class="android.widget.FrameLayout" package="com.android.systemui"
        bounds="[0,0][1080,2160]">
    <node class="android.widget.TextView" package="com.android.systemui"
          resource-id="com.android.systemui:id/notification"
          text="{SECRET_TEXT}" content-desc="{OWNER_DESC}"
          bounds="[0,200][1080,400]" />
    <node class="android.widget.EditText" package="com.android.systemui"
          resource-id="com.android.systemui:id/pinEntry"
          text="" content-desc="Password" password="true" focused="true"
          clickable="true" bounds="[100,900][980,1000]" />
    <node class="android.widget.Button" package="com.android.systemui"
          resource-id="com.android.systemui:id/key1" text="1"
          clickable="true" bounds="[0,1000][360,1200]" />
  </node>
</hierarchy>
"""

INERT_DUMP = """<?xml version='1.0' encoding='UTF-8'?>
<hierarchy rotation="0">
  <node class="android.widget.FrameLayout" package="com.android.systemui"
        bounds="[0,0][1080,2160]">
    <node class="android.widget.TextView" package="com.android.systemui"
          text="12:45" bounds="[0,100][1080,300]" />
  </node>
</hierarchy>
"""

WINDOW_LOCKED = """
  mCurrentFocus=Window{abc u0 Keyguard}
  mDreamingLockscreen=true
  mFocusedApp=null
"""

WINDOW_UNLOCKED = """
  mCurrentFocus=Window{def u0 com.example/com.example.Main}
  mDreamingLockscreen=false
"""


class FakeClient:
    adb_path = "adb"

    def __init__(self, dump=LOCKED_DUMP, window=WINDOW_LOCKED, serial="SERIAL123"):
        self.serial = serial
        self._dump = dump
        self._window = window
        self.props = {
            "ro.product.manufacturer": "Pixelish",
            "ro.product.model": "PX-7",
            "ro.build.version.release": "15",
            "ro.build.version.sdk": "35",
            "ro.sf.lcd_density": "420",
        }

    def devices(self):
        return [Device(serial=self.serial, state="device")]

    def getprop(self, name):
        return self.props.get(name, "")

    def dumpsys(self, service):
        return self._window

    def wm_size(self):
        return (1080, 2160)

    def dump_ui(self):
        if isinstance(self._dump, Exception):
            raise self._dump
        return self._dump


# --- the privacy promise --------------------------------------------------


def test_no_on_screen_text_reaches_the_report():
    report = run_probe(FakeClient(), "1.2.3")
    blob = json.dumps(report.__dict__) + format_report(report)

    # The two fields that hold whatever the screen is showing.
    assert SECRET_TEXT not in blob
    assert OWNER_DESC not in blob
    assert "Jane" not in blob
    # It still counted the node it refused to quote.
    assert report.nodes == 4


def test_the_serial_is_hashed_not_recorded():
    report = run_probe(FakeClient(serial="RF8M902KLMN"), "1.2.3")
    blob = json.dumps(report.__dict__) + format_report(report)

    assert "RF8M902KLMN" not in blob
    assert report.device_id == device_id("RF8M902KLMN")
    assert len(report.device_id) == 12


def test_device_id_is_stable_and_not_the_serial():
    assert device_id("ABC") == device_id("ABC")
    assert device_id("ABC") != device_id("ABD")
    assert "ABC" not in device_id("ABC")
    assert device_id("") == ""


def test_identifiers_are_kept_because_they_are_not_user_content():
    report = run_probe(FakeClient(), "1.2.3")
    assert "com.android.systemui:id/pinEntry" in report.resource_ids
    assert report.classes["android.widget.Button"] == 1
    assert "com.android.systemui" in report.packages


# --- verdicts --------------------------------------------------------------


def test_a_mapped_keyguard_passes():
    report = run_probe(FakeClient(), "1.2.3")
    assert report.verdict == PASS
    assert report.dump_ok is True
    assert report.keyguard == "locked"
    assert report.password_fields == 1
    assert report.editable == 1
    assert report.actionable == 2
    assert report.dump_size == [1080, 2160]


def test_a_refused_dump_fails_without_raising():
    client = FakeClient(dump=DumpUnavailable("uiautomator refused this screen"))
    report = run_probe(client, "1.2.3")

    assert report.verdict == FAIL
    assert report.dump_ok is False
    assert "refused" in report.dump_error
    assert any("manual layout" in n for n in report.notes)


def test_a_dump_with_nothing_clickable_is_partial():
    report = run_probe(FakeClient(dump=INERT_DUMP), "1.2.3")
    assert report.verdict == PARTIAL
    assert report.actionable == 0
    assert any("nothing clickable" in n for n in report.notes)


def test_unparseable_output_is_reported_as_a_failed_dump():
    report = run_probe(FakeClient(dump="not xml at all <<<"), "1.2.3")
    assert report.dump_ok is False
    assert report.verdict == FAIL
    assert "did not parse" in report.dump_error


def test_an_unlocked_phone_is_flagged_as_saying_little():
    report = run_probe(FakeClient(window=WINDOW_UNLOCKED), "1.2.3")
    assert report.keyguard == "unlocked"
    assert any("does not appear to be locked" in n for n in report.notes)


def test_a_locked_screen_with_no_password_field_is_called_out():
    locked_no_pin = LOCKED_DUMP.replace('password="true"', 'password="false"')
    report = run_probe(FakeClient(dump=locked_no_pin), "1.2.3")
    assert report.password_fields == 0
    assert any("no password/PIN field" in n for n in report.notes)


# --- resilience ------------------------------------------------------------


def test_a_broken_getprop_does_not_abort_the_probe():
    class NoProps(FakeClient):
        def getprop(self, name):
            raise RuntimeError("device went away")

    report = run_probe(NoProps(), "1.2.3")

    assert report.verdict == PASS          # the dump is what matters
    assert report.model == ""
    assert any("getprop" in n for n in report.notes)


def test_a_broken_dumpsys_leaves_the_keyguard_unknown():
    class NoDumpsys(FakeClient):
        def dumpsys(self, service):
            raise RuntimeError("permission denied")

    report = run_probe(NoDumpsys(), "1.2.3")

    assert report.keyguard == "unknown"
    assert any("dumpsys window failed" in n for n in report.notes)


# --- keyguard detection ----------------------------------------------------


@pytest.mark.parametrize(
    "dump, expected",
    [
        ("mDreamingLockscreen=true", "locked"),
        ("  mDreamingLockscreen=false  ", "unlocked"),
        ("mShowingLockscreen=true", "locked"),
        ("isStatusBarKeyguard=true", "locked"),
        ("mKeyguardShowing=true", "locked"),
        ("nothing useful here", "unknown"),
        ("", "unknown"),
    ],
)
def test_keyguard_state_reads_what_it_can_and_admits_what_it_cannot(dump, expected):
    assert keyguard_state(dump) == expected


# --- the command ------------------------------------------------------------


class _Cfg:
    def __init__(self, path):
        self.data_dir = path

    def ensure_dirs(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)


class _Out:
    def __init__(self):
        self.text = ""

    def write(self, s):
        self.text += s

    def flush(self):
        pass


def test_probe_cli_prints_and_saves_a_report(tmp_path):
    out = _Out()
    rc = probe_cli(FakeClient(), _Cfg(tmp_path / "data"), "1.2.3", out=out)

    assert rc == 0
    assert "GhostTap probe - PASS" in out.text
    saved = list((tmp_path / "data").glob("probe-*.json"))
    assert len(saved) == 1
    data = json.loads(saved[0].read_text(encoding="utf-8"))
    assert data["verdict"] == PASS
    # The saved file is the thing people attach, so it is held to the same bar.
    assert SECRET_TEXT not in saved[0].read_text(encoding="utf-8")


def test_probe_cli_reports_a_failed_dump_with_a_nonzero_exit(tmp_path):
    client = FakeClient(dump=DumpUnavailable("locked out"))
    out = _Out()

    rc = probe_cli(client, _Cfg(tmp_path / "data"), "1.2.3", out=out)

    assert rc == 1
    assert "FAIL" in out.text
    assert list((tmp_path / "data").glob("probe-*.json"))  # still saved


def test_probe_cli_says_so_when_there_is_no_device(tmp_path):
    class NoDevice(FakeClient):
        def devices(self):
            return [Device(serial="X1", state="unauthorized")]

    out = _Out()
    rc = probe_cli(NoDevice(), _Cfg(tmp_path / "data"), "1.2.3", out=out)

    assert rc == 2
    assert "No authorized device" in out.text
    assert "unauthorized" in out.text


def test_probe_cli_reports_a_missing_adb(tmp_path):
    class NoAdb(FakeClient):
        def devices(self):
            raise FileNotFoundError("adb not found")

    out = _Out()
    rc = probe_cli(NoAdb(), _Cfg(tmp_path / "data"), "1.2.3", out=out)

    assert rc == 2
    assert "Could not run adb" in out.text


def test_the_formatted_report_states_the_privacy_guarantee():
    text = format_report(run_probe(FakeClient(), "1.2.3"))
    assert "No on-screen text is recorded" in text
    assert "Pixelish PX-7" in text
    assert "SDK 35" in text
