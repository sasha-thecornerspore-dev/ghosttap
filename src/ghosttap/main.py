from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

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


def device_label(client, serial: str) -> str:
    """"Pixel 7 (1A2B3C)" when the phone answers, bare serial when it does not.

    Two phones on one desk are two serials, and a serial says nothing about
    which handset it is. The model name is what makes both the choice and the
    window title readable. Best effort: a phone that will not answer getprop is
    still perfectly drivable, so a failure here must cost the name, not the run.
    """
    try:
        model = client.for_serial(serial).getprop("ro.product.model")
    except Exception:
        model = ""
    return f"{model} ({serial})" if model else serial


def pick_device(client: AdbClient, ask=None, choose=None) -> str | None:
    """The serial to drive, or None if the user gave up.

    Reports failure through a dialog rather than stdout: the packaged build is
    windowed and has no console, so a printed message is invisible there - the
    app would simply never appear. Offers Retry so plugging the phone in, or
    accepting the prompt on it, does not mean relaunching.

    With one phone authorized that phone is the answer and nothing is asked.
    With two, `choose` asks which: taking the first would be a coin flip whose
    result is invisible, since the screen being driven is the one you cannot
    see. Cancelling the choice means no, not "then use the other one".

    `ask(detail) -> bool` is the retry prompt and `choose(client, devices) ->
    serial | None` the picker; both injectable for tests.
    """
    ask = ask or _ask_retry
    choose = choose or _ask_which_device
    while True:
        try:
            devices = client.devices()
        except Exception as exc:
            # Covers the other silent failure: adb missing or not executable.
            detail = f"Could not run adb at:\n{client.adb_path}\n\n{exc}"
        else:
            ready = [d for d in devices if d.state == "device"]
            if len(ready) == 1:
                return ready[0].serial
            if ready:
                return choose(client, ready)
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


def _ask_which_device(client, devices) -> str | None:
    labels = {device_label(client, d.serial): d.serial for d in devices}
    choice, ok = QInputDialog.getItem(
        None,
        "GhostTap - which phone?",
        "More than one phone is authorized. Operate which one?",
        list(labels),
        0,
        False,  # not editable: a typed-over label would be no device at all
    )
    if not ok:
        return None
    return labels.get(choice)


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
        device=device_label(client, serial),
        update=update,
        profile=profile,
        on_profile_saved=persist,
    )
    window.refresh()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
