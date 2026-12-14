"""`ghosttap --probe`: does uiautomator map THIS phone's lock screen?

Everything GhostTap does rests on `uiautomator dump` still working on a screen
that blocks pixel capture. That has been verified on one device. This produces
a report a contributor can paste into an issue, so the answer becomes a table
instead of an assumption.

Privacy: the report is meant to be published, so it carries no on-screen text.
Node `text` and `content_desc` are the two fields that hold what the screen is
actually showing -- a notification, a message, an owner name on a keyguard --
and neither is ever recorded, only counted. Class names, package names and
resource ids are developer-authored identifiers, not user content, and they are
what makes a report useful for building a layout later. The serial is a hardware
identifier, so only a hash of it is kept, which still lets duplicate
submissions be spotted.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .adb import AdbError
from .hierarchy import actionable, flatten, parse, screen_size

PASS = "PASS"
PARTIAL = "PARTIAL"
FAIL = "FAIL"

_PROPS = [
    ("manufacturer", "ro.product.manufacturer"),
    ("model", "ro.product.model"),
    ("android_release", "ro.build.version.release"),
    ("sdk", "ro.build.version.sdk"),
    ("density", "ro.sf.lcd_density"),
]


@dataclass
class ProbeReport:
    ghosttap_version: str = ""
    taken_at: str = ""
    # A hash, never the serial: the serial identifies the handset.
    device_id: str = ""
    manufacturer: str = ""
    model: str = ""
    android_release: str = ""
    sdk: str = ""
    density: str = ""
    wm_size: list[int] = field(default_factory=list)
    keyguard: str = "unknown"      # locked | unlocked | unknown
    focus: str = ""
    dump_ok: bool = False
    dump_error: str = ""
    dump_size: list[int] = field(default_factory=list)
    nodes: int = 0
    actionable: int = 0
    editable: int = 0
    password_fields: int = 0
    classes: dict[str, int] = field(default_factory=dict)
    packages: dict[str, int] = field(default_factory=dict)
    resource_ids: list[str] = field(default_factory=list)
    verdict: str = FAIL
    notes: list[str] = field(default_factory=list)


def device_id(serial: str) -> str:
    """A stable, non-reversible stand-in for the serial."""
    if not serial:
        return ""
    return hashlib.sha256(serial.encode("utf-8")).hexdigest()[:12]


def keyguard_state(window_dump: str) -> str:
    """locked / unlocked / unknown, from `dumpsys window`.

    Best effort by design: the field names differ across OEMs and Android
    versions, so an unrecognised dump says "unknown" rather than guessing.
    """
    for line in window_dump.splitlines():
        stripped = line.strip()
        for key in ("mDreamingLockscreen", "mShowingLockscreen"):
            if stripped.startswith(key + "="):
                value = stripped[len(key) + 1 :].split()[0].strip().lower()
                if value in ("true", "false"):
                    return "locked" if value == "true" else "unlocked"
    squashed = "".join(window_dump.split()).lower()
    for key in ("isstatusbarkeyguard=true", "keyguardshowing=true", "mkeyguardshowing=true"):
        if key in squashed:
            return "locked"
    return "unknown"


def focus_line(window_dump: str) -> str:
    for line in window_dump.splitlines():
        if "mCurrentFocus" in line:
            return line.strip()
    return ""


def _summarise(xml: str, report: ProbeReport) -> None:
    tree = parse(xml)
    all_nodes = flatten(tree)
    # flatten() includes the <hierarchy> root, which is an XML container rather
    # than anything on screen. Counting it would inflate every report by one and
    # list "hierarchy" among the widget classes, which makes reports from
    # different devices harder to compare.
    nodes = [n for n in all_nodes if n is not tree]
    report.nodes = len(nodes)
    report.actionable = len(actionable(nodes))
    report.editable = sum(1 for n in nodes if n.editable)
    report.password_fields = sum(1 for n in nodes if n.password)
    report.dump_size = list(screen_size(all_nodes))
    # Identifiers only. Deliberately not node.text or node.content_desc: those
    # two hold whatever the screen is displaying.
    report.classes = dict(Counter(n.cls for n in nodes if n.cls).most_common())
    report.packages = dict(Counter(n.package for n in nodes if n.package).most_common())
    report.resource_ids = sorted({n.resource_id for n in nodes if n.resource_id})


def _decide(report: ProbeReport) -> None:
    if not report.dump_ok:
        report.verdict = FAIL
        report.notes.append(
            "uiautomator would not dump this screen, so GhostTap cannot map it. "
            "A manual layout is the only route here."
        )
        return
    if report.actionable == 0:
        report.verdict = PARTIAL
        report.notes.append(
            "The dump succeeded but exposed nothing clickable, so there is "
            "nothing to tap. Treat this as 'maps, but not usefully'."
        )
    else:
        report.verdict = PASS

    if report.keyguard == "locked" and report.password_fields == 0:
        report.notes.append(
            "Locked, but no password/PIN field was exposed: typing a PIN will "
            "have no target. Worth reporting - it is the interesting case."
        )
    if report.keyguard != "locked":
        report.notes.append(
            "The phone does not appear to be locked, so this says little about "
            "the keyguard. Lock the screen and probe again."
        )


def run_probe(client, version: str = "") -> ProbeReport:
    """Gather one report. Never raises: a failure anywhere is a finding."""
    report = ProbeReport(
        ghosttap_version=version,
        taken_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        device_id=device_id(getattr(client, "serial", "") or ""),
    )

    for attr, prop in _PROPS:
        try:
            setattr(report, attr, client.getprop(prop))
        except Exception as exc:  # noqa: BLE001
            report.notes.append(f"getprop {prop} failed: {exc}")

    try:
        report.wm_size = list(client.wm_size())
    except Exception as exc:  # noqa: BLE001
        report.notes.append(f"wm size failed: {exc}")

    try:
        window = client.dumpsys("window")
    except Exception as exc:  # noqa: BLE001
        window = ""
        report.notes.append(f"dumpsys window failed: {exc}")
    report.keyguard = keyguard_state(window)
    report.focus = focus_line(window)

    try:
        xml = client.dump_ui()
    except AdbError as exc:
        report.dump_error = str(exc)
    except Exception as exc:  # noqa: BLE001
        report.dump_error = f"{type(exc).__name__}: {exc}"
    else:
        report.dump_ok = True
        try:
            _summarise(xml, report)
        except Exception as exc:  # noqa: BLE001
            # A dump that cannot be parsed is itself the finding.
            report.dump_ok = False
            report.dump_error = f"dump did not parse: {exc}"

    _decide(report)
    return report


def format_report(report: ProbeReport) -> str:
    """The paste-into-an-issue form."""
    size = "x".join(str(n) for n in report.wm_size) or "?"
    dump_size = "x".join(str(n) for n in report.dump_size) or "?"
    lines = [
        f"GhostTap probe - {report.verdict}",
        "=" * 32,
        f"ghosttap     : {report.ghosttap_version or '?'}",
        f"taken        : {report.taken_at}",
        f"device       : {report.manufacturer or '?'} {report.model or '?'}",
        f"android      : {report.android_release or '?'} (SDK {report.sdk or '?'})",
        f"screen       : {size}  density {report.density or '?'}",
        f"device id    : {report.device_id or '?'}  (hash of the serial)",
        f"keyguard     : {report.keyguard}",
        f"focus        : {report.focus or '(none reported)'}",
        "",
        f"dump         : {'ok' if report.dump_ok else 'FAILED'}",
    ]
    if report.dump_error:
        lines.append(f"dump error   : {report.dump_error}")
    if report.dump_ok:
        lines += [
            f"dump size    : {dump_size}",
            f"nodes        : {report.nodes}",
            f"actionable   : {report.actionable}",
            f"editable     : {report.editable}",
            f"password     : {report.password_fields}",
        ]
        if report.classes:
            lines.append("classes      :")
            for cls, count in list(report.classes.items())[:12]:
                lines.append(f"  {count:>4}  {cls}")
        if report.packages:
            lines.append("packages     : " + ", ".join(list(report.packages)[:6]))
    if report.notes:
        lines.append("")
        lines.append("notes:")
        lines += [f"  - {note}" for note in report.notes]
    lines += [
        "",
        "No on-screen text is recorded: node text and content descriptions are",
        "counted, never stored, so this report is safe to post publicly.",
    ]
    return "\n".join(lines)


def probe_cli(client, cfg, version: str = "", out=None) -> int:
    """`--probe` end to end. Returns a process exit code.

    Writes the report to the data directory as well as printing it, because the
    packaged build is windowed and has no console to print to.
    """
    import sys

    out = out or sys.stdout
    try:
        devices = client.devices()
    except Exception as exc:  # noqa: BLE001
        print(f"Could not run adb at {client.adb_path}: {exc}", file=out)
        return 2
    ready = [d for d in devices if d.state == "device"]
    if not ready:
        seen = ", ".join(f"{d.serial} ({d.state})" for d in devices) or "nothing"
        print(f"No authorized device to probe. adb sees: {seen}", file=out)
        return 2
    client.serial = ready[0].serial

    report = run_probe(client, version)
    text = format_report(report)
    print(text, file=out)

    cfg.ensure_dirs()
    stamp = report.taken_at.replace(":", "").replace("-", "")
    path = Path(cfg.data_dir) / f"probe-{stamp}.json"
    try:
        path.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
        print(f"\nSaved: {path}", file=out)
    except OSError as exc:
        print(f"\nCould not save the report: {exc}", file=out)

    # PARTIAL is still a usable submission, so only an outright FAIL is an
    # error exit; a probe that ran is not a broken command.
    return 0 if report.verdict in (PASS, PARTIAL) else 1
