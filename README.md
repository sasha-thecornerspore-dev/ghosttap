# GhostTap

**Operate an Android phone from your PC when the screen is black or broken.**

When you mirror a phone with [scrcpy](https://github.com/Genymobile/scrcpy), any
screen that sets `FLAG_SECURE` — the lock‑screen keyguard, banking apps, PIN and
password prompts — comes through as **solid black**, because the OS excludes those
surfaces from screen capture. The same blackout happens, permanently, when a
phone's display is physically **cracked or dead** but the device still runs and
answers over USB.

GhostTap works around that. `FLAG_SECURE` blocks the *pixels*, not the
*accessibility tree*, so `adb shell uiautomator dump` still reports every button's
exact position and label even while the mirror is black. GhostTap reads that dump,
**reconstructs the screen as labeled, clickable buttons**, and taps the real phone
when you click one — no root, no app installed on the phone.

> Built for operating **your own** device that you can already reach over USB
> debugging. It does not bypass anyone else's security and it cannot recover the
> pixels of a secure surface — it reconstructs the *layout* from the phone's own
> accessibility data.

---

## Features

- **Reconstructed screen** — a clickable map of the current screen, rebuilt from
  the accessibility dump; works when scrcpy shows only black.
- **Manual layouts** — when a screen exposes no map at all, save a working
  screen's geometry once and drive that screen from the remembered positions.
  Stored per device in `~/.ghosttap/profiles.json`; a layout button can tap,
  send a keycode, or inject text.
- **Deepest‑element tapping** — clicking a control taps the most specific element
  under your cursor (lists and nested views behave correctly).
- **Hardware keys** — Back, Home, Recents, Power, Volume up/down, plus
  Wake and Sleep.
- **Gestures** — drag on the canvas to swipe, hold to long‑press. A swipe needs
  no mapped element under it, so you can scroll a list on a screen that
  exposes nothing at all; the status line names the device coordinates it
  sent, which on an invisible screen is the only confirmation you get.
- **Safe typing (no blind input)** — a dedicated text box with a **Type** button
  (injects text, does *not* submit) and a separate **Enter** button, plus a
  confirm preview. For password/PIN fields the preview is masked (dots + digit
  count) so you can verify the length without ever displaying the value.
- **Target awareness** — shows which field your text will land in, or warns when
  nothing typable is focused.
- **Self‑update** — checks GitHub Releases on launch and offers a newer build.
- **Secret‑safe** — a typed PIN is never logged, never shown in an error, and
  never leaves your machine.

## Requirements

- **adb** (bundled with [scrcpy](https://github.com/Genymobile/scrcpy), or the
  Android platform‑tools). GhostTap finds `adb` on your `PATH`; otherwise set
  `GHOSTTAP_ADB` to its full path.
- A device with **USB debugging** enabled and authorized (`adb devices` shows it
  as `device`).
- No root required.

## Install

### Download a build (recommended)
Grab the latest **Windows `.exe`** or **macOS `.app`** from the
[Releases page](https://github.com/sasha-thecornerspore-dev/ghosttap/releases).

Because the builds are not code‑signed yet, your OS will warn on first run:
- **Windows:** SmartScreen → *More info* → *Run anyway*.
- **macOS:** right‑click the app → *Open* → *Open* (Gatekeeper, "unidentified
  developer").

### Verifying a download
Each build is published with a `.sha256` file beside it, so you can confirm the
binary you downloaded is the one the release workflow built. Compare the two:

```bash
# macOS / Linux / Git Bash
shasum -a 256 -c GhostTap-windows.exe.sha256
```

```powershell
# Windows PowerShell
(Get-FileHash -Algorithm SHA256 GhostTap-windows.exe).Hash -eq `
  ((Get-Content GhostTap-windows.exe.sha256) -split '\s+')[0].ToUpper()
```

This proves the file arrived intact and unaltered since the build. It is not a
signature: the checksums are published in the same place as the builds, so
anyone who could replace a build could replace its checksum too. Code‑signing
is the real fix and is still on the roadmap.

### Run from source
```bash
git clone https://github.com/sasha-thecornerspore-dev/ghosttap
cd ghosttap
pip install -e .
ghosttap          # or:  PYTHONPATH=src python -m ghosttap.main
```

## Usage

1. Connect the phone over USB, enable USB debugging, and accept the prompt.
2. Launch GhostTap. It picks the first authorized device and draws the current
   screen as buttons.
3. Click a button to tap the phone; the view refreshes automatically. Use
   **Refresh** after you navigate on the phone.

```bash
ghosttap            # launch the panel
ghosttap --probe    # report whether uiautomator maps this phone's lock screen
ghosttap --version
```

### Walkthrough: unlock a black lock screen
1. With the keyguard showing (black in scrcpy), click **Refresh**. GhostTap shows
   whatever the prompt exposes — often the password field.
2. The **Typing into:** line shows the target field.
3. Type your PIN in the box → **Type**. The confirm shows masked dots + the digit
   count; approve it. This injects the PIN but does **not** submit.
4. Glance at the phone to confirm, then click **Enter** to submit.

### When a screen exposes no map
Some keyguards refuse `uiautomator dump` outright, and GhostTap says so rather
than showing a stale screen. Use a manual layout:

1. On a screen that *does* map — the same PIN pad after one successful unlock,
   or the equivalent screen on a working phone — click **Save screen as
   layout** and name it.
2. Back on the screen that will not map, pick the layout from **Screen map:**.
   The buttons come from the saved geometry, so nothing is read from the phone.
3. Click as usual. Taps go to the real device coordinates.

Layouts are plain JSON, so you can also measure a pad by hand and add
`"action": "key"` or `"action": "text"` buttons to it.

### Walkthrough: operate a cracked screen
The reconstructed panel is a full remote: click controls, use the hardware keys,
and type into fields exactly as above, entirely from the PC.

See [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) for more, and
[`docs/superpowers/specs`](docs/superpowers/specs) for the design.

## How it works

```
adb (uiautomator dump) ──▶ hierarchy (parse XML → Node tree, pick actionable)
                              │
                              ▼
                     panel_model (scale to canvas, map click → device tap)
                              │
                              ▼
                     panel (PySide6 window: draw, route clicks, safe typing)
```

Each layer is small and independently tested. `adb.py` shells out with argument
lists (never shell strings); the GUI holds no geometry logic, so the tricky parts
are covered by unit tests.

## Configuration

| Variable | Meaning |
|----------|---------|
| `GHOSTTAP_ADB` | Full path to the `adb` binary (overrides auto‑detection). |
| `GHOSTTAP_HOME` | Data directory for device profiles (default `~/.ghosttap`). |

## Compatibility: does it work on *your* phone?

GhostTap rests on a single assumption — that `uiautomator dump` still describes
a screen which blocks pixel capture. That is confirmed on one device. Every
other phone is an open question, and OEM keyguards differ.

To check yours:

1. **Lock the phone.** The keyguard is the case that matters; a probe of an
   unlocked screen says little, and the report will tell you so.
2. Run `ghosttap --probe`.

It prints a verdict — **PASS** (the keyguard maps and exposes something to tap),
**PARTIAL** (it maps but exposes nothing clickable) or **FAIL** (`uiautomator`
refuses the screen entirely) — and saves the same report as JSON under
`~/.ghosttap/`.

The report is built to be published. It records node classes, package names and
resource ids, which are developer‑authored identifiers, and counts everything
else. It never stores node `text` or `content-desc` — the two fields holding
whatever the screen is actually displaying — and the serial appears only as a
hash. Please attach one to an issue either way: a **FAIL** is as useful as a
**PASS**, because the point is an honest table rather than a hopeful one.

### Known devices

| Phone | Android | Unlocked screen | Keyguard |
| --- | --- | --- | --- |
| Pixel 3a XL (`bonito`) | 12 (SDK 32) | maps — 234 nodes, 29 actionable | not yet probed |

The two columns are different questions and only the second is GhostTap's
premise. **Unlocked screen** says the `adb` and `uiautomator` path works on the
phone at all, which is worth knowing but is not the claim. **Keyguard** stays
empty until someone probes a *locked* phone, because a probe of an unlocked one
cannot answer it — the report says so itself when it sees an unlocked screen,
and an empty cell here means nobody has checked yet, not that it failed.

## Development

```bash
pip install -e .[dev]
QT_QPA_PLATFORM=offscreen python -m pytest -q   # run the test suite
python packaging/build.py                        # build a local binary
```

## Roadmap

- AI agent: drive the phone from a natural‑language goal over the accessibility
  tree.
- Overlay mode: draw the reconstructed map directly on top of the scrcpy window.
- Device picker, code‑signed builds.

## License

[MIT](LICENSE) © 2026 Alexander Mitriache

GhostTap's own code is MIT. It builds on [PySide6](https://pypi.org/project/PySide6/)
(Qt for Python), which is LGPL‑3.0: Qt is linked dynamically, so distributing a
build does not place GhostTap's own terms under the LGPL.
