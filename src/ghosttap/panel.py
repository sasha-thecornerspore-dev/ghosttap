from __future__ import annotations

import time

from PySide6.QtCore import (
    QObject,
    QRect,
    QRunnable,
    Qt,
    QThreadPool,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QComboBox,
    QInputDialog,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .adb import DumpUnavailable
from .hierarchy import parse, flatten, actionable, label, screen_size
from .panel_model import (
    DrawButton,
    build_buttons,
    buttons_from_layout,
    classify_gesture,
    focused_field,
    preview_text,
)
from .profiles import LayoutButton, ManualLayout
from .update import check_for_update

# Android keycodes used by the hardware-key row.
_KEY_BACK = 4
_KEY_HOME = 3
_KEY_RECENTS = 187
_KEY_POWER = 26
_KEY_ENTER = 66
_KEY_VOLUME_UP = 24
_KEY_VOLUME_DOWN = 25


class _JobSignals(QObject):
    """Carries a worker's outcome back to the GUI thread.

    Qt delivers signals emitted from a worker thread to a receiver living on
    the GUI thread via its event loop, so the slots run where it is safe to
    touch widgets.
    """

    done = Signal(object)
    failed = Signal(object)


class _Job(QRunnable):
    """One adb call, run off the GUI thread.

    `work` must not touch any widget -- it runs on a pool thread. Everything it
    returns is handed to the GUI thread through _JobSignals.
    """

    def __init__(self, work, signals: _JobSignals):
        super().__init__()
        self._work = work
        self._signals = signals

    def run(self) -> None:  # noqa: D102 (Qt signature)
        try:
            result = self._work()
        except Exception as exc:  # noqa: BLE001 - reported, never swallowed
            self._signals.failed.emit(exc)
        else:
            self._signals.done.emit(result)


class _Canvas(QWidget):
    """Draws DrawButtons and routes clicks back to the owning PanelWindow."""

    def __init__(self, owner: "PanelWindow"):
        super().__init__()
        self._owner = owner
        self.setMinimumSize(owner.canvas[0], owner.canvas[1])

    def paintEvent(self, event):  # noqa: N802 (Qt signature)
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(20, 20, 24))
        pen = QPen(QColor(0, 200, 255))
        pen.setWidth(2)
        painter.setPen(pen)
        for btn in self._owner.buttons:
            left, top, right, bottom = btn.rect
            rect = QRect(left, top, right - left, bottom - top)
            painter.drawRect(rect)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, btn.label)

    def mousePressEvent(self, event):  # noqa: N802 (Qt signature)
        pos = event.position()
        self._owner.handle_press(int(pos.x()), int(pos.y()))

    def mouseReleaseEvent(self, event):  # noqa: N802 (Qt signature)
        # Where the press ends decides what it was: a tap, a drag or a hold.
        pos = event.position()
        self._owner.handle_release(int(pos.x()), int(pos.y()))


class PanelWindow(QWidget):
    def __init__(
        self,
        client,
        screen: tuple[int, int],
        canvas: tuple[int, int] = (450, 900),
        device: str = "",
        update=None,
        background: bool = True,
        profile=None,
        on_profile_saved=None,
    ):
        super().__init__()
        self.client = client
        self.screen = screen
        self.canvas = canvas
        self.buttons: list[DrawButton] = []

        # Target field for the next typing action, refreshed with the screen.
        self._target_label = ""
        self._target_is_password = False
        # Confirm hook -- swapped out in tests so the dialog never blocks.
        self._confirm = self._gui_confirm
        # Update state; `update` is a Release (newer) or None. The checker is a
        # hook so tests can drive it without touching the network.
        self._update = update
        self._update_check = lambda: check_for_update(__version__)

        # Manual layouts answer the screen uiautomator will not map -- the
        # fallback the status line already tells people to reach for. The
        # profile holds them per device; on_profile_saved persists it.
        self._profile = profile
        self._on_profile_saved = on_profile_saved
        self._manual: str | None = None
        self._nodes: list = []
        self._loading_layouts = False
        self._ask_name = self._gui_ask_name

        # An adb call takes 0.5-3s, and a dump that fights for idle takes up to
        # ~10s. Run them on a pool thread so the window keeps painting and the
        # app does not look hung. `background=False` runs them inline, which
        # keeps tests synchronous.
        self._submit = self._submit_async if background else self._submit_inline
        self._busy = False
        # Where and when the mouse went down, so a release can be classified.
        # The clock is a hook so tests can pick a hold duration outright.
        self._press: tuple[int, int, float] | None = None
        self._clock = time.monotonic
        # Signal objects must outlive the job that emits through them.
        self._jobs: list[_JobSignals] = []

        # Which phone this window drives. With two connected, and both
        # screens dark, the title is the only standing answer to that.
        title = f"GhostTap {__version__}"
        if device:
            title += f" - {device}"
        self.setWindowTitle(title)
        root = QVBoxLayout(self)

        self.status = QLabel("Ready.")
        root.addWidget(self.status)

        self.update_banner = QLabel("")
        self.update_banner.setStyleSheet("color: #0c8; font-weight: bold;")
        root.addWidget(self.update_banner)
        if self._update is not None:
            self._show_update_banner(self._update)

        header = QHBoxLayout()
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        header.addWidget(refresh_btn)
        updates_btn = QPushButton("Check for updates")
        updates_btn.clicked.connect(self._check_updates)
        header.addWidget(updates_btn)
        root.addLayout(header)

        # The canvas keeps its logical size inside a scroll area so the input
        # controls below are always visible, however small the window is.
        self._canvas = _Canvas(self)
        scroll = QScrollArea()
        scroll.setWidget(self._canvas)
        scroll.setWidgetResizable(False)
        root.addWidget(scroll, stretch=1)

        keys = QHBoxLayout()
        for name, code in [
            ("Back", _KEY_BACK),
            ("Home", _KEY_HOME),
            ("Recents", _KEY_RECENTS),
            ("Power", _KEY_POWER),
            ("Vol+", _KEY_VOLUME_UP),
            ("Vol-", _KEY_VOLUME_DOWN),
        ]:
            b = QPushButton(name)
            b.clicked.connect(lambda _checked=False, c=code: self._safe(lambda: self.client.keyevent(c)))
            keys.addWidget(b)
        wake_btn = QPushButton("Wake")
        wake_btn.clicked.connect(self._wake)
        keys.addWidget(wake_btn)
        sleep_btn = QPushButton("Sleep")
        sleep_btn.clicked.connect(self._sleep)
        keys.addWidget(sleep_btn)
        root.addLayout(keys)

        layout_row = QHBoxLayout()
        layout_row.addWidget(QLabel("Screen map:"))
        self._layout_box = QComboBox()
        self._layout_box.currentIndexChanged.connect(self._on_layout_changed)
        layout_row.addWidget(self._layout_box, stretch=1)
        save_layout_btn = QPushButton("Save screen as layout")
        save_layout_btn.clicked.connect(self._save_current_as_layout)
        layout_row.addWidget(save_layout_btn)
        root.addLayout(layout_row)

        self._target_lbl = QLabel("Typing into: (no field focused — tap one first)")
        root.addWidget(self._target_lbl)

        text_row = QHBoxLayout()
        self._text = QLineEdit()
        self._text.setPlaceholderText("type text / PIN")
        self._text.setEchoMode(QLineEdit.EchoMode.Password)
        type_btn = QPushButton("Type")
        type_btn.clicked.connect(self._type_text)
        enter_btn = QPushButton("Enter")
        enter_btn.clicked.connect(self._press_enter)
        text_row.addWidget(self._text)
        text_row.addWidget(type_btn)
        text_row.addWidget(enter_btn)
        root.addLayout(text_row)

        self._reload_layout_box()
        self.resize(480, 780)

    # ---- job plumbing -----------------------------------------------------

    def _submit_async(self, work, on_done, on_error) -> None:
        signals = _JobSignals()
        signals.done.connect(on_done)
        signals.failed.connect(on_error)
        self._jobs.append(signals)
        QThreadPool.globalInstance().start(_Job(work, signals))

    def _submit_inline(self, work, on_done, on_error) -> None:
        """Same contract, no thread. Keeps tests deterministic."""
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001
            on_error(exc)
        else:
            on_done(result)

    def _finish(self) -> None:
        self._busy = False
        self._jobs.clear()

    # ---- reading the screen ----------------------------------------------

    def refresh(self) -> None:
        """Re-read the device screen. Returns immediately; the panel updates
        when the dump arrives."""
        if self._manual is not None:
            # The point of a manual layout is that this screen refuses to dump,
            # so do not spend ten seconds proving it again.
            self._apply_manual_layout(self._manual)
            return
        if self._busy:
            return
        self._busy = True
        self.status.setText("Reading screen…")
        self._submit(self._read_screen, self._on_screen, self._on_screen_error)

    def _read_screen(self):
        """Runs on a pool thread: adb plus pure parsing, and no widget access.

        The screen size comes from the dump rather than a value read once at
        startup, so the click-to-tap mapping follows rotation.
        """
        xml = self.client.dump_ui()
        nodes = flatten(parse(xml))
        try:
            focus = self.client.current_focus()
        except Exception:  # noqa: BLE001 - focus is a nicety, not the point
            focus = ""
        return nodes, screen_size(nodes), focus

    def _on_screen(self, result) -> None:
        nodes, size, focus = result
        # Kept so a live screen can be frozen into a manual layout.
        self._nodes = nodes
        # (0, 0) means the dump carried no geometry; the previous size is then
        # the best guess available.
        if size != (0, 0):
            self.screen = size
        self.buttons = build_buttons(nodes, self.screen, self.canvas)
        self._update_target(nodes)
        width, height = self.screen
        self.status.setText(
            f"{len(self.buttons)} elements · {width}x{height} · {focus}"
        )
        self._finish()
        self._canvas.update()

    def _on_screen_error(self, exc: BaseException) -> None:
        self.buttons = []
        self._update_target([])
        if isinstance(exc, DumpUnavailable):
            self.status.setText(
                "This screen exposed no map (locked/secure). "
                "Use a manual layout or type a blind PIN."
            )
        else:
            self.status.setText(f"Error: {exc}")
        self._finish()
        self._canvas.update()

    def _update_target(self, nodes) -> None:
        node = focused_field(nodes)
        if node is None:
            self._target_label = ""
            self._target_is_password = False
            self._target_lbl.setText("Typing into: (no field focused — tap one first)")
        else:
            self._target_label = label(node)
            self._target_is_password = node.password
            kind = "password/PIN" if node.password else "text"
            self._target_lbl.setText(f"Typing into: {self._target_label}  [{kind} field]")

    # ---- acting on the device ---------------------------------------------

    def handle_press(self, x: int, y: int) -> None:
        self._press = (x, y, self._clock())

    def handle_release(self, x: int, y: int) -> None:
        """Turn a completed press into a tap, a swipe or a long press."""
        if self._press is None:
            # A release with no press of ours -- the window took focus back
            # mid-drag, say. Guessing where it started could swipe anywhere,
            # so drop it.
            return
        px, py, started = self._press
        self._press = None
        held_ms = int((self._clock() - started) * 1000)
        gesture = classify_gesture((px, py), (x, y), held_ms, self.screen, self.canvas)
        if gesture.kind == "tap":
            # Taps stay button-driven: a tap on empty canvas is almost always a
            # misclick, and a blind tap on nothing is not worth sending.
            self.handle_click(px, py)
            return
        self._send_gesture(gesture)

    def _send_gesture(self, gesture) -> None:
        """Send a swipe or long press. Both are `input swipe`; a long press is
        one whose ends coincide."""
        x1, y1 = gesture.start
        x2, y2 = gesture.end
        if gesture.kind == "long_press":
            note = f"Long press at {x1},{y1}…"
        else:
            note = f"Swipe {x1},{y1} → {x2},{y2}…"
        # Unlike a tap, a gesture carries no label, so the status line names the
        # device coordinates: on a screen you cannot see, that is the only
        # feedback that it went where you meant.
        self._safe(lambda: self.client.swipe(x1, y1, x2, y2, gesture.ms), note=note)

    def handle_click(self, x: int, y: int) -> None:
        best = None
        best_area = None
        for btn in self.buttons:
            left, top, right, bottom = btn.rect
            if left <= x <= right and top <= y <= bottom:
                area = (right - left) * (bottom - top)
                if best_area is None or area < best_area:
                    best_area = area
                    best = btn
        if best is not None:
            action = self._action_for(best)
            if action is not None:
                self._safe(action)

    def _action_for(self, btn: DrawButton):
        """What a click on this button does on the device, or None when the
        layout that produced it is malformed."""
        if btn.action == "key":
            try:
                code = int(btn.value)
            except ValueError:
                # Layout files are editable by hand, so a bad keycode is a
                # user-facing error rather than a crash.
                self.status.setText(
                    f"Layout button {btn.label!r} has a bad keycode: {btn.value!r}"
                )
                return None
            return lambda: self.client.keyevent(code)
        if btn.action == "text":
            return lambda: self.client.input_text(btn.value)
        return lambda: self.client.tap(*btn.tap)

    # ---- manual layouts ---------------------------------------------------

    LIVE = "Live (uiautomator)"

    def _layout_names(self) -> list[str]:
        if self._profile is None:
            return []
        return sorted(self._profile.manual_layouts)

    def _reload_layout_box(self) -> None:
        # Repopulating fires currentIndexChanged; the guard stops that being
        # read as the user choosing something.
        self._loading_layouts = True
        try:
            self._layout_box.clear()
            self._layout_box.addItem(self.LIVE)
            for name in self._layout_names():
                self._layout_box.addItem(name)
            self._layout_box.setCurrentIndex(0)
        finally:
            self._loading_layouts = False
        self._manual = None

    def _on_layout_changed(self, index: int) -> None:
        if self._loading_layouts or index < 0:
            return
        name = self._layout_box.itemText(index)
        self._manual = None if name == self.LIVE else name
        self.refresh()

    def _apply_manual_layout(self, name: str) -> None:
        layout = None
        if self._profile is not None:
            layout = self._profile.manual_layouts.get(name)
        if layout is None:
            self.buttons = []
            self.status.setText(f"No manual layout named {name!r}.")
            self._canvas.update()
            return
        # Replay against the screen the layout was captured at when the live
        # size is still unknown -- which is the normal case here, because
        # manual layouts exist for screens that never dump, and an undumped
        # screen leaves self.screen at the (0, 0) placeholder. scale_factor
        # reads (0, 0) as 1.0, so a 1080-wide keypad would be drawn 1:1 on a
        # 540-wide canvas, putting most of the buttons past the edge with
        # nothing on screen saying why.
        if self.screen == (0, 0) and self._profile is not None:
            # Adopted, not just borrowed for the drawing: self.screen is also
            # what an on-canvas swipe inverts through, so leaving it at (0, 0)
            # would map gestures 1:1 as well. Taps are unaffected either way --
            # a layout's tap coordinates are already device coordinates and are
            # sent exactly as recorded.
            self.screen = self._profile.screen
        self.buttons = buttons_from_layout(layout, self.screen, self.canvas)
        # A stored layout says nothing about what is focused right now.
        self._update_target([])
        width, height = self.screen
        # Say so rather than printing 0x0: with a size from neither the device
        # nor the profile, the drawn positions really are unreliable, and the
        # status line is the only place that can admit it.
        size = f"{width}x{height}" if width > 0 and height > 0 else "size unknown"
        self.status.setText(
            f"Manual layout {name!r} - {len(self.buttons)} buttons - {size} "
            "- remembered positions, not read from the device"
        )
        self._canvas.update()

    def _save_current_as_layout(self) -> None:
        if self._profile is None:
            self.status.setText("No device profile, so there is nowhere to save a layout.")
            return
        if not self._nodes:
            self.status.setText("Nothing to save yet - read a live screen first.")
            return
        name = self._ask_name()
        if not name:
            return
        buttons = [
            LayoutButton(label=label(node), bounds=node.bounds)
            for node in actionable(self._nodes)
        ]
        self._profile.manual_layouts[name] = ManualLayout(name=name, buttons=buttons)
        if self._profile.screen == (0, 0):
            self._profile.screen = self.screen
        if self._on_profile_saved is not None:
            self._on_profile_saved()
        self._reload_layout_box()
        self.status.setText(f"Saved layout {name!r} with {len(buttons)} buttons.")

    def _gui_ask_name(self) -> str:
        name, ok = QInputDialog.getText(self, "Save screen as layout", "Layout name:")
        return name.strip() if ok else ""

    def _type_text(self) -> None:
        """Inject the text box into the device's focused field — but do NOT
        press Enter. The user reviews on the phone, then presses Enter
        separately, so nothing is submitted blindly."""
        text = self._text.text()
        if not text:
            self.status.setText("Nothing to type.")
            return
        if self._busy:
            self.status.setText("Busy — try again in a moment.")
            return
        target = self._target_label or "(no field detected — type anyway?)"
        # The dialog belongs on the GUI thread, so confirm before dispatching.
        if not self._confirm(preview_text(text, self._target_is_password), target):
            self.status.setText("Type cancelled.")
            return
        self._busy = True
        self.status.setText("Typing…")
        self._submit(
            lambda: self.client.input_text(text),
            lambda _result: self._on_typed(),
            self._on_type_error,
        )

    def _on_typed(self) -> None:
        self._text.clear()
        self.status.setText(
            f"Typed into {self._target_label or 'field'} — review on the phone, then press Enter."
        )
        self._finish()

    def _on_type_error(self, exc: BaseException) -> None:
        # Never include the exception text — it can contain the typed secret.
        self.status.setText("Error: failed to type text")
        self._finish()

    def _press_enter(self) -> None:
        self._safe(lambda: self.client.keyevent(_KEY_ENTER))

    def _wake(self) -> None:
        self._safe(self.client.wake, note="Waking the screen…")

    def _sleep(self) -> None:
        self._safe(self.client.sleep, note="Putting the screen to sleep…")

    def _safe(self, action, note: str = "Working…") -> None:
        """Run a device action off the GUI thread, then re-read the screen."""
        if self._busy:
            return
        self._busy = True
        self.status.setText(note)
        self._submit(action, lambda _result: self._after_action(), self._on_screen_error)

    def _after_action(self) -> None:
        # A device action likely changed the screen; clear busy first so the
        # re-dump is not rejected by its own guard.
        self._finish()
        self.refresh()

    # ---- updates ----------------------------------------------------------

    def _gui_confirm(self, preview: str, target: str) -> bool:
        reply = QMessageBox.question(
            self,
            "Confirm type",
            f"Type this into {target}?\n\n    {preview}\n\n"
            "(Enter is NOT pressed — you press it separately once it looks right.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _show_update_banner(self, release) -> None:
        self._update = release
        self.update_banner.setText(
            f"Update available: {release.tag} (you have {__version__}). "
            "Click 'Check for updates' to download."
        )

    def _check_updates(self) -> None:
        release = self._update_check()
        if release is None:
            self.status.setText(f"Up to date (v{__version__}).")
            return
        self._show_update_banner(release)
        # Prefer the release page; fall back to the first asset's download URL.
        builds = release.binary_assets()
        target = release.url or (builds[0][1] if builds else "")
        if target:
            QDesktopServices.openUrl(QUrl(target))
        self.status.setText(f"Opening download for {release.tag}…")

    def closeEvent(self, event):  # noqa: N802 (Qt signature)
        # Let an in-flight adb call finish rather than tearing its thread down.
        QThreadPool.globalInstance().waitForDone(3000)
        super().closeEvent(event)
