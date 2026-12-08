# TrafficTracker validation

Release target: Windows 10/11 x64. Built and exercised on Windows 11 x64 on 2026-10-28.

## Completed

- 24 accounting, decoding, identity, persistence, filter, pause, overflow, retry, CSV, portable-path and read-only report tests pass.
- Native x64 ETW structure sizes and offsets are checked.
- TCP/UDP IPv4/IPv6 fixtures check byte count, payload PID, direction, IP address and port decoding. Connection, retransmission and copy events are excluded.
- Baseline/reset accounting, Windows-local calendar boundaries, IPv4-mapped loopback filtering, process reuse rejection and executable grouping are tested.
- SQLite additive updates, reopening history, exclusive range ends, app/process/destination queries, interface separation, retention and integrity checks pass.
- Pause intervals reject delayed ETW events; a failed database transaction is buffered and retried without losing the test's byte totals. Destination overflow preserves cumulative app bytes and marks lost destination detail.
- Source desktop UI checks navigate all four pages, wait for each of six time-period results, export CSV and inspect per-app process/destination details using clearly labeled QA fixtures.
- Application-window-only captures are generated in build/qa-*.png. QA fixtures live only in isolated build/qa-fixture-* directories; no fixture history is included in the release executable.
- The one-file executable is built with all Python/Tk, SQLite, ctypes and psutil dependencies embedded.
- Packaged-runtime launch tests remove Python from PATH and set deliberately invalid PYTHONHOME/PYTHONPATH values. The isolated bundled runtime still starts, records real adapter counters, reports database integrity and exits cleanly.
- The portable executable's own path is recovered from its launcher so administrator relaunch and portable.flag data storage use the original executable directory. A normal no-switch launch from a different workspace directory created its history beside an isolated executable copy.
- A packaged `--tray` UI run started hidden with a working tray icon, completed all four pages and all six periods, hid and restored the window, and exited cleanly. The one-file IExpress wrapper requires `/Q "/C:TrackerRuntime.exe boot.py --tray"`; a plain executable `--tray` argument does not launch.
- A second packaged launch for the same data folder exited quietly. The database contained one session, confirming that it did not start another collector.
- `tools/report.py` read a live WAL database in read-only mode in the test suite, and reported real adapter totals from a short headless run. It uses the current IPv4 default-route adapter for historical summaries.

## Environment limits

The execution sandbox is not an elevated Windows session. ETW StartTrace returns Windows access denied; the app detects this and continues adapter monitoring, with an administrator-mode action available to the user. Live elevated process attribution, real provider payloads under load and UAC interaction have not been validated here. Decoder coverage uses byte fixtures, not a claim of captured elevated traffic.

The packaged UI run successfully registered a tray icon and tested hidden startup, hide and restore handlers, and cleanup. This confirms the behavior in this Windows 11 session. If the icon cannot be registered on another machine, `--tray` leaves the window visible and closing it exits cleanly.

Only Windows 11 x64 has been exercised. A separate Windows 10 and elevated-session acceptance run remains desirable. The executable is unsigned.

IExpress does not accept a plain `TrafficTracker.exe --tray` launch. Use the documented `/Q "/C:TrackerRuntime.exe boot.py --tray"` form. An isolated launch confirmed that a path with spaces for the executable itself works. The IExpress `/C:` form did not accept an embedded quoted path for a custom `--report` argument in that test; custom packaged command arguments containing spaces remain unverified. Portable sign-in and portable elevation do not need embedded path arguments.

## Evidence and reproduction

- tests/test_core.py — 22 automated tests.
- tools/ui_validate.py — source UI, labeled fixture data and application-window captures.
- tools/verify_package.py — final executable, isolated runtime and live adapter sampling.
- tools/verify_gui_package.py — final packaged desktop UI and observed runtime resource use.
- tools/verify_default_launch.py — isolated portable no-switch launch.
- tools/verify_single_instance.py — two packaged launches with one data folder.
- tests/test_report.py — live WAL report and portable executable-path checks.
- build/package-verification.json — packaged runtime results.
- build/packaged-ui.json — packaged desktop UI results.
- build/default-launch-verification.json — normal portable launch results.
- build/single-instance-verification.json — one-session duplicate-launch result.
- build/qa-ui-report.json — fixture-backed source UI results.
- dist/build-manifest.json — executable size, bundled dependency versions and SHA-256.

Run tests and build commands from README.md. The development machine's installed Python is needed only to rebuild; it is not needed to run dist/TrafficTracker.exe.

## Normal launch and resource observations

A separate no-switch launch check starts an isolated copy of TrafficTracker.exe with its actual embedded default command and portable.flag, observes its main window and saved adapter history, closes only the window belonging to the launched runtime, and confirms a completed session and a clean SQLite integrity check. It uses a data folder beside that copy, without touching old LOCALAPPDATA history.

The packaged UI verification observed a peak runtime working set of about 47 MiB. Its test run included startup and repeated navigation/range queries; this is not a high-bandwidth ETW load benchmark. Exact measurements are in build/packaged-ui.json.

