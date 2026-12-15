from __future__ import annotations

from dataclasses import dataclass

from .hierarchy import Node, actionable, label, center
from .profiles import ManualLayout


def focused_field(nodes: list[Node]) -> Node | None:
    """The text field a typed string would land in: the focused editable node,
    else the first editable node, else None (nothing typable on screen)."""
    editables = [n for n in nodes if n.editable and n.enabled]
    for node in editables:
        if node.focused:
            return node
    return editables[0] if editables else None


def preview_text(text: str, is_password: bool) -> str:
    """A human-readable preview of what will be typed, for the confirm step.
    Password/PIN fields are masked (dots + digit count) so the value is never
    shown; other fields show the literal text."""
    if is_password:
        n = len(text)
        return "*" * n + f"  ({n} digit{'s' if n != 1 else ''})"
    return text


@dataclass
class DrawButton:
    label: str
    rect: tuple[int, int, int, int]   # scaled to the canvas
    tap: tuple[int, int]              # device coordinate to send to `input tap`
    # What a click does on the device. Nodes read from a dump are always taps;
    # a manual layout may instead carry a keycode or a string to inject, so the
    # action has to survive the trip into the GUI or a layout's Back key would
    # silently become a tap on wherever Back used to be.
    action: str = "tap"               # "tap" | "key" | "text"
    value: str = ""                   # keycode (action="key") or text


def scale_factor(screen: tuple[int, int], canvas: tuple[int, int]) -> float:
    sw, sh = screen
    cw, ch = canvas
    if sw <= 0 or sh <= 0:
        return 1.0
    return min(cw / sw, ch / sh)


def _scaled_rect(bounds: tuple[int, int, int, int], f: float) -> tuple[int, int, int, int]:
    left, top, right, bottom = bounds
    return (int(left * f), int(top * f), int(right * f), int(bottom * f))


# A press that moves no further than this many canvas pixels is a tap, not a
# swipe: fingers on a trackpad and hands on a mouse both wobble a little.
TAP_SLOP_PX = 12
# Hold this long on the canvas to mean "long press"...
LONG_PRESS_MS = 500
# ...and ask the device to hold at least this long. Android's own long-press
# threshold is around 500ms, so sending exactly that is a coin flip; the margin
# makes a deliberate long press land as one.
LONG_PRESS_SEND_MS = 600
# `input swipe` with a near-zero duration is a fling the device may discard.
MIN_SWIPE_MS = 50


@dataclass
class Gesture:
    """What a press-drag-release on the canvas means on the device.

    Both ends are device coordinates, so the GUI never does arithmetic. A tap
    and a long press have start == end; a long press is sent as a zero-length
    swipe, which is how Android expresses "hold here".
    """

    kind: str                  # "tap" | "swipe" | "long_press"
    start: tuple[int, int]
    end: tuple[int, int]
    ms: int


def to_device(
    point: tuple[int, int],
    screen: tuple[int, int],
    canvas: tuple[int, int],
) -> tuple[int, int]:
    """Map a canvas pixel back to a device coordinate.

    The inverse of the scaling `build_buttons` applies. Results are clamped
    into the screen, because the canvas is letterboxed when its aspect ratio
    differs from the phone's: a press in that margin scales to a coordinate
    off the edge of the display, which the device would silently ignore.
    """
    f = scale_factor(screen, canvas)
    x, y = point
    if f <= 0:
        return (int(x), int(y))
    dx, dy = int(x / f), int(y / f)
    sw, sh = screen
    if sw <= 0 or sh <= 0:
        # No known screen size, so there is nothing to clamp against.
        return (dx, dy)
    return (max(0, min(dx, sw - 1)), max(0, min(dy, sh - 1)))


def classify_gesture(
    start_canvas: tuple[int, int],
    end_canvas: tuple[int, int],
    held_ms: int,
    screen: tuple[int, int],
    canvas: tuple[int, int],
    slop: int = TAP_SLOP_PX,
    long_press_ms: int = LONG_PRESS_MS,
) -> Gesture:
    """Decide whether a press was a tap, a swipe or a long press.

    Distance is judged in canvas pixels, where the user actually moved, rather
    than in device pixels: on a 1080-wide phone drawn 450 wide, the same wobble
    would otherwise count as more than twice the movement.
    """
    sx, sy = start_canvas
    ex, ey = end_canvas
    moved = max(abs(ex - sx), abs(ey - sy))
    a = to_device(start_canvas, screen, canvas)
    if moved > slop:
        b = to_device(end_canvas, screen, canvas)
        return Gesture("swipe", a, b, max(held_ms, MIN_SWIPE_MS))
    if held_ms >= long_press_ms:
        return Gesture("long_press", a, a, max(held_ms, LONG_PRESS_SEND_MS))
    return Gesture("tap", a, a, held_ms)


def build_buttons(
    nodes: list[Node],
    screen: tuple[int, int],
    canvas: tuple[int, int],
) -> list[DrawButton]:
    f = scale_factor(screen, canvas)
    buttons: list[DrawButton] = []
    for node in actionable(nodes):
        buttons.append(
            DrawButton(
                label=label(node),
                rect=_scaled_rect(node.bounds, f),
                tap=center(node),
            )
        )
    return buttons


def buttons_from_layout(
    layout: ManualLayout,
    screen: tuple[int, int],
    canvas: tuple[int, int],
) -> list[DrawButton]:
    f = scale_factor(screen, canvas)
    buttons: list[DrawButton] = []
    for btn in layout.buttons:
        left, top, right, bottom = btn.bounds
        buttons.append(
            DrawButton(
                label=btn.label,
                rect=_scaled_rect(btn.bounds, f),
                tap=((left + right) // 2, (top + bottom) // 2),
                action=btn.action,
                value=btn.value,
            )
        )
    return buttons
