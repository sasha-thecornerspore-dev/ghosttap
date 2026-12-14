from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .adb import AdbClient
from .config import Config, resolve_adb
from .panel import PanelWindow
from .probe import probe_cli
from .profiles import ProfileStore, load_store, save_store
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


_USAGE = """GhostTap - operate an Android phone whose screen you cannot see.

  ghosttap            launch the panel
  ghosttap --probe    report whether uiautomator maps this phone's lock screen
  ghosttap --version  print the version
"""


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--help" in argv or "-h" in argv:
        print(_USAGE)
        return 0
    if "--version" in argv:
        print(__version__)
        return 0

    cfg = Config()
    cfg.ensure_dirs()
    client = AdbClient(resolve_adb(cfg.adb_path))

    if "--probe" in argv:
        # No GUI: the probe reports in text and must not pop a retry dialog.
        return probe_cli(client, cfg, __version__)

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

    # Per-device manual layouts, so a screen that will not dump can still be
    # driven from remembered geometry. Loading must not be fatal: a corrupt or
    # hand-edited profiles.json should cost the layouts, not the whole app.
    try:
        store = load_store(cfg.profiles_path)
    except Exception as exc:
        print(f"Ignoring unreadable {cfg.profiles_path}: {exc}", file=sys.stderr)
        store = ProfileStore()
    profile = store.get_or_create(serial)

    def persist() -> None:
        save_store(store, cfg.profiles_path)

    window = PanelWindow(
        client,
        screen=screen,
        update=update,
        profile=profile,
        on_profile_saved=persist,
    )
    window.refresh()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
