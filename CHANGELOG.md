# Changelog

Notable changes to GhostTap. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Everything under **Unreleased** is on `main` but not in any published build:
the newest release is still `v0.1.0`, so a downloaded binary has none of it.

## [Unreleased]

### Added

- **Device picker.** With two or more authorized phones, GhostTap asks which to
  drive instead of taking whichever `adb` listed first. Phones are listed by
  model name, since a bare serial does not say which handset is which, and the
  chosen one is named in the window title. Picking wrong is the one mistake
  this tool cannot show you, because the screen being driven is the screen you
  cannot see.
- **`ghosttap --probe`.** Reports whether `uiautomator` maps a given phone's
  keyguard — PASS, PARTIAL or FAIL — and saves the same report as JSON under
  `~/.ghosttap/`. Built to be published: it records node classes, package names
  and resource ids, counts everything else, never stores node `text` or
  `content-desc`, and includes the serial only as a hash. It also refuses to
  draw a conclusion from an unlocked screen.
- **On-canvas gestures.** Press-drag-release sends a swipe; press and hold
  sends a long press, which Android expresses as a zero-length swipe. Wobble
  under 12 canvas pixels still counts as a tap.
- **Wake and Sleep buttons** for the hardware-key row.
- **Manual layouts.** Remembered button positions per device, so a screen
  `uiautomator` will not map can still be driven. The status line had been
  telling people to use these before anything connected them.
- **A SHA-256 checksum beside every release build.** Written in `sha256sum -c`
  format so the command in the README works as printed. This catches corruption
  and accidental substitution, not a compromised release: the checksums sit in
  the same place as the builds.

### Fixed

- **Manual layouts are replayed at the size they were recorded at.** A screen
  that never dumps leaves the live size unknown, which scaled as 1:1 and drew a
  1080-wide layout off the edge of a 540-wide canvas — on exactly the phones
  these layouts exist for. The recorded size is adopted, so on-canvas gestures
  map through it too.
- **Wrong-tap bugs** in dump freshness, rotation handling, typing and startup.
  `uiautomator dump` exits 0 even when it fails and leaves the previous dump
  file in place, so a blind read returned a stale screen and every tap derived
  from it landed in the wrong place.
- The update button can no longer open a checksum file instead of the app.

### Changed

- **PyQt6 to PySide6**, clearing the license conflict.
- `adb` calls run off the GUI thread, so the window keeps painting during a
  dump that can take up to ten seconds.
- Line endings are pinned with `.gitattributes`.

## [0.1.0]

First release: read the accessibility tree over `adb` and rebuild an
unviewable screen as labelled, tappable buttons.
