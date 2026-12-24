from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass


class AdbError(RuntimeError):
    """An adb command exited non-zero or produced unusable output."""


class DumpUnavailable(AdbError):
    """uiautomator dump returned no usable hierarchy (e.g. a locked keyguard)."""


@dataclass
class Device:
    serial: str
    state: str


class AdbClient:
    def __init__(self, adb_path: str, serial: str | None = None, timeout: float = 20.0):
        self.adb_path = adb_path
        self.serial = serial
        self.timeout = timeout

    def _run(
        self,
        args: list[str],
        use_serial: bool = True,
        timeout: float | None = None,
        merge_stderr: bool = False,
    ) -> str:
        cmd = [self.adb_path]
        if use_serial and self.serial:
            cmd += ["-s", self.serial]
        cmd += args
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout or self.timeout,
        )
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip()
            raise AdbError(f"adb {' '.join(args)} failed: {detail}")
        if merge_stderr and proc.stderr:
            # Some on-device tools report failure on stderr while exiting 0.
            return proc.stdout + proc.stderr
        return proc.stdout

    def devices(self) -> list[Device]:
        out = self._run(["devices"], use_serial=False)
        result: list[Device] = []
        for line in out.splitlines()[1:]:
            line = line.strip()
            if not line or "\t" not in line:
                continue
            serial, state = line.split("\t", 1)
            result.append(Device(serial.strip(), state.strip()))
        return result

    def for_serial(self, serial: str) -> "AdbClient":
        """A second client aimed at another device.

        The device picker has to read a property from every attached phone
        before any of them is the chosen one. Assigning self.serial to do that
        would leave the wrong device selected if a read raised halfway
        through, and every later tap would go to that phone.
        """
        return AdbClient(self.adb_path, serial=serial, timeout=self.timeout)

    # /data/local/tmp is always writable by the shell user and is unaffected by
    # scoped storage, unlike /sdcard on some devices and OEM skins.
    _DUMP_PATH = "/data/local/tmp/ghosttap_dump.xml"

    def dump_ui(self) -> str:
        """Return the current accessibility hierarchy as XML.

        `uiautomator dump` exits 0 even when it fails: it waits ~10s for the UI
        to go idle and prints `ERROR: could not get idle state.` on any screen
        that keeps animating (an animated lock-screen clock is enough), or
        `ERROR: null root node ...` when it cannot read the window at all. It
        then leaves the *previous* dump file in place, so reading the file blind
        returns a stale screen and every tap derived from it lands in the wrong
        place — the worst failure this tool can have.

        Guarded two ways: the file is removed first, so a stale read is
        impossible, and an ERROR from the dump itself raises DumpUnavailable.
        """
        # Best effort — a shell that refuses `rm` is still covered by the
        # ERROR check and by `cat` failing on a missing file.
        try:
            self._run(["shell", "rm", "-f", self._DUMP_PATH])
        except AdbError:
            pass

        out = self._run(
            ["shell", "uiautomator", "dump", self._DUMP_PATH], merge_stderr=True
        )
        # Deliberately a broad match. Over-detecting costs a retryable message;
        # under-detecting sends taps to coordinates from the previous screen, so
        # do not narrow this to the two known wordings.
        if "ERROR" in out.upper():
            raise DumpUnavailable(f"uiautomator refused this screen: {out.strip()}")

        try:
            xml = self._run(["exec-out", "cat", self._DUMP_PATH])
        except AdbError as exc:
            # No file: the dump did not actually run, whatever it printed.
            raise DumpUnavailable(f"uiautomator wrote no dump: {exc}") from exc
        if "<hierarchy" not in xml:
            raise DumpUnavailable("uiautomator dump returned no hierarchy")
        return xml

    def tap(self, x: int, y: int) -> None:
        self._run(["shell", "input", "tap", str(x), str(y)])

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 200) -> None:
        self._run(["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms)])

    def input_text(self, s: str) -> None:
        """Type `s` into whatever field the device has focused.

        `adb shell input text ...` is reassembled and re-parsed by a shell on
        the device, so an unquoted argument lets it reinterpret `$ ; & | < > " '`
        — a password containing any of them is mistyped or silently truncated.
        Quoting for that remote shell fixes every such character, and spaces
        inside the quotes are typed literally, so the old `%s` substitution is
        no longer needed.

        Remaining limit: Android's own `input text` converts a literal `%s` in
        its argument to a space and offers no escape for it.
        """
        self._run(["shell", "input", "text", shlex.quote(s)])

    def keyevent(self, code: int) -> None:
        self._run(["shell", "input", "keyevent", str(code)])

    def wm_size(self) -> tuple[int, int]:
        """The panel's size as the window manager reports it.

        Only a startup hint: this is reported in the panel's native orientation
        and does not follow rotation. The authoritative, rotation-correct size
        comes from each dump via `hierarchy.screen_size`.
        """
        out = self._run(["shell", "wm", "size"])
        target = None
        for line in out.splitlines():
            if "Override size" in line:
                target = line
        if target is None:
            for line in out.splitlines():
                if "Physical size" in line:
                    target = line
        if target is None:
            raise AdbError(f"could not parse wm size from: {out!r}")
        w_str, h_str = target.split(":", 1)[1].strip().lower().split("x")
        return (int(w_str), int(h_str))

    def getprop(self, name: str) -> str:
        """One device property, or "" when it is unset."""
        return self._run(["shell", "getprop", name]).strip()

    def dumpsys(self, service: str) -> str:
        """Raw `dumpsys <service>` output. Parsing lives with the caller, so
        it stays testable without a device."""
        return self._run(["shell", "dumpsys", service])

    def current_focus(self) -> str:
        out = self._run(["shell", "dumpsys", "window"])
        for line in out.splitlines():
            if "mCurrentFocus" in line:
                return line.strip()
        return ""

    def wake(self) -> None:
        self.keyevent(224)

    def sleep(self) -> None:
        self.keyevent(223)
