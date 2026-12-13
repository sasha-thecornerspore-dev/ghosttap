from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .adb import AdbClient
from .config import Config, resolve_adb
from .panel import PanelWindow
from .update import check_for_update

_NO_DEVICE = (
    "No authorized Android device.\n\n"
    "1. Connect the phone over USB.\n"
    "2. Enable USB debugging (Settings -> Developer options).\n"
    "3. Accept the 'Allow USB debugging?' prompt on the phone.\n\n"
    "`adb devices` should list it as 'device', not 'unauthorized' "
    "or 'offline'."
)


def pick_device(client: AdbClient, ask=None) -> str | None:
    """The first authorized serial, or None if the user gave up.

    Reports failure through a dialog rather than stdout: the packaged build is
    windowed and has no console, so a printed message is invisible there - the
    app would simply never appear. Offers Retry so plugging the phone in, or
    accepting the prompt on it, does not mean relaunching.

    `ask(detail) -> bool` is the retry prompt; injectable for tests.
    """
    ask = ask or _ask_retry
    while True:
        try:
            devices = client.devices()
        except Exception as exc:
            # Covers the other silent failure: adb missing or not executable.
            detail = f"Could not run adb at:\n{client.adb_path}\n\n{exc}"
        else:
            ready = [d for d in devices if d.state == "device"]
            if ready:
                return ready[0].serial
            seen = ", ".join(f"{d.serial} ({d.state})" for d in devices)
            detail = _NO_DEVICE + (f"\n\nadb currently sees: {seen}" if seen else "")

        print(detail, file=sys.stderr)  # still useful when run from a terminal
        if not ask(detail):
            return None


def _ask_retry(detail: str) -> bool:
    reply = QMessageBox.warning(
        None,
        "GhostTap - no device",
        detail,
        QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Retry,
    )
    return reply == QMessageBox.StandardButton.Retry


def main() -> int:
    cfg = Config()
    cfg.ensure_dirs()
    client = AdbClient(resolve_adb(cfg.adb_path))

    # Build the QApplication before the device check: that check reports
    # failure in a dialog, and a dialog needs an application to exist.
    app = QApplication(sys.argv)

    serial = pick_device(client)
    if serial is None:
        return 1
    client.serial = serial

    # A startup hint only. The real, rotation-correct size is read from every
    # dump in PanelWindow.refresh(); (0, 0) just means "not known yet" and is
    # replaced by the first successful dump. Never guess a size here - a wrong
    # one silently sends every tap to the wrong coordinates.
    try:
        screen = client.wm_size()
    except Exception:
        screen = (0, 0)

    # One-off, best-effort update check (swallows offline/errors, short timeout).
    update = check_for_update(__version__)

    window = PanelWindow(client, screen=screen, update=update)
    window.refresh()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
