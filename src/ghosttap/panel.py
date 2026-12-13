from __future__ import annotations

from PyQt6.QtCore import (
    QObject,
    QRect,
    QRunnable,
    Qt,
    QThreadPool,
    QUrl,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .adb import DumpUnavailable
from .hierarchy import parse, flatten, label, screen_size
from .panel_model import DrawButton, build_buttons, focused_field, preview_text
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

    done = pyqtSignal(object)
    failed = pyqtSignal(object)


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
        self._owner.handle_click(int(pos.x()), int(pos.y()))


class PanelWindow(QWidget):
    def __init__(
        self,
        client,
        screen: tuple[int, int],
        canvas: tuple[int, int] = (450, 900),
        update=None,
        background: bool = True,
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

        # An adb call takes 0.5-3s, and a dump that fights for idle takes up to
        # ~10s. Run them on a pool thread so the window keeps painting and the
        # app does not look hung. `background=False` runs them inline, which
        # keeps tests synchronous.
        self._submit = self._submit_async if background else self._submit_inline
        self._busy = False
        # Signal objects must outlive the job that emits through them.
        self._jobs: list[_JobSignals] = []

        self.setWindowTitle(f"GhostTap {__version__}")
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
        root.addLayout(keys)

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
            self._safe(lambda b=best: self.client.tap(*b.tap))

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

    def _safe(self, action) -> None:
        """Run a device action off the GUI thread, then re-read the screen."""
        if self._busy:
            return
        self._busy = True
        self.status.setText("Working…")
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
        target = release.url or (release.assets[0][1] if release.assets else "")
        if target:
            QDesktopServices.openUrl(QUrl(target))
        self.status.setText(f"Opening download for {release.tag}…")

    def closeEvent(self, event):  # noqa: N802 (Qt signature)
        # Let an in-flight adb call finish rather than tearing its thread down.
        QThreadPool.globalInstance().waitForDone(3000)
        super().closeEvent(event)
