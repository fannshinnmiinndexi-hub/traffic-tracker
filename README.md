# TrafficTracker

English | [中文](README.zh.md)

<p>
  <a href="https://github.com/fannshinnmiinndexi-hub/traffic-tracker/releases/latest"><img alt="Version 1.1" src="https://img.shields.io/badge/version-1.1-d97757?style=flat-square"></a>
  <img alt="Windows 10 and 11 x64, portable" src="https://img.shields.io/badge/Windows-10%20%7C%2011%20x64%2C%20portable-3b82c4?style=flat-square">
  <img alt="Local only, no telemetry" src="https://img.shields.io/badge/data-local%20only%2C%20no%20telemetry-3a9f6b?style=flat-square">
  <img alt="33 tests" src="https://img.shields.io/badge/tests-33%20passing-3a9f6b?style=flat-square">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-7a7870?style=flat-square"></a>
</p>

Portable, local-first Windows network traffic analytics. Target: Windows 10/11 x64. See how much data each app and each site uses, today or over the last 30 days, without anything leaving your computer.

<img alt="The Overview page: download and upload speed, data used today, tracked apps, a traffic history chart and the apps that used the most data" src="docs/images/overview.png">

<table>
<tr><td><img alt="The Sites page: data per site through Clash Verge, with route and top app" src="docs/images/sites.png"></td><td><img alt="One app's detail: its traffic over the day, and its remote addresses, ports and protocols" src="docs/images/app-detail.png"></td></tr>
<tr><td align="center">Sites, through Clash Verge</td><td align="center">One app in detail</td></tr>
</table>

The pictures use made-up example data (example apps, `.example` sites and documentation-range addresses), not a real computer's traffic.

## Run

Download `TrafficTracker-v1.1.exe` from [the latest release](https://github.com/fannshinnmiinndexi-hub/traffic-tracker/releases/latest) and open it, or build it yourself into `dist\` with `tools\build.py` (each build has its version in the file name; exit an older running copy first, since one data folder allows one running copy). Python, .NET, drivers and installers are not required. The executable includes its own isolated Python/Tk runtime and expands it into a temporary folder while running.

The app accepts `--tray` to collect with the window hidden in the notification area. The one-file IExpress executable requires its launch wrapper: `"C:\path\to\TrafficTracker-v1.1.exe" /Q "/C:TrackerRuntime.exe boot.py --tray"`. Plain `TrafficTracker.exe --tray` is not accepted by IExpress. If the tray icon cannot be created, the window stays visible. A second launch for the same data folder exits quietly; it never starts another collector or ETW session. Open the running window from its tray icon.

Adapter monitoring works as a normal user. Click **Enable app tracking**, or right-click the executable and choose **Run as administrator**, for per-application TCP/UDP collection. Windows will show its normal administrator consent dialog. No service or startup task is installed.

The app starts collecting when it opens. Historical data from before the first run cannot be recovered. Closing the window keeps collection in the tray by default. Click the tray icon to reopen; use **Settings → Exit TrafficTracker** or Ctrl+Q to stop completely.

## Analytics

- Total upload/download speeds, sampled once per second.
- Persistent uploaded/downloaded bytes for every observed network adapter.
- Real-time (last 60 seconds), last hour, today, yesterday, last 7 days and last 30 days.
- Executable-based app grouping, application icon/path when available, contribution percentage and numeric sorting/search.
- Per-app historical charts, individual process identities, remote IPv4/IPv6 endpoints, ports and TCP/UDP breakdown.
- Automatic default-route interface selection and custom selection of one or more adapters.
- CSV export (Ctrl+E), collection pause, optional public-IP filter, configurable 7–365 day retention, diagnostics and rotating local logs.

## Sites (through Clash Verge)

The **Sites** page shows traffic per site (for example youtube.com, with its hosts, apps and routes) for the same periods. It reads Clash Verge's core (mihomo) through its local controller pipe `\\.\pipe\verge-mihomo`, once a second; no Clash Verge setting and no administrator rights are needed. In TUN mode every app's traffic passes through Clash; with only the system proxy, apps that ignore the proxy are not seen. Clash's own relay hops in a proxy chain ("Inner" connections) are left out, since they repeat the bytes of the sites routed through them. Bytes a connection moves just before it closes are taken from Clash's overall totals and given to the connections that closed; with none, they show as `(short connections)`. Site history starts with version 1.1. Site and app totals measure different layers; do not add them together. If Clash Verge is not running, the page says so and tracking resumes when it starts.

## Measurement boundaries

The adapter cards measure Windows interface counters. Application rows measure ETW TCP/UDP send/receive byte operations across **all interfaces**, independently of the adapter selection. These sources measure different network layers and must not be added together or expected to match. ICMP and link-layer overhead are not attributed to applications. Retransmission/copy events are excluded from application accounting.

VPNs, proxies and local tunnels can attribute encrypted traffic to the tunnel executable and obscure the final destination. Combining tunnel and physical adapters can double-count the same traffic. Automatic selection uses the current IPv4 default route; IPv6-only users should select an adapter explicitly. For history comparisons, choose a specific adapter if the default route has changed.

On the Applications page, destinations are remote IPs, ports and transport protocols, not website names or URLs (see Sites). No reverse DNS or packet-content capture is performed. Loopback is excluded from application traffic by default. Public-only filtering affects future application collection; it does not change adapter totals or previously recorded history.

Minute buckets store history; “Last hour” begins at the start of that minute. Today/yesterday use Windows' local calendar. Unobserved chart intervals are blank. Collection pauses, sleep, clock changes and periods when the app is closed leave gaps. ETW loss, decoding errors and destination overflow are exposed in diagnostics. Unresolved/exited processes remain explicitly unidentified rather than being assigned to a new owner of the same PID.

## Data

This release includes `dist\portable.flag`, so data is stored beside the executable in `dist\TrafficTracker-data`:

- `traffic.sqlite3`: SQLite history in WAL mode.
- `settings.json`: local preferences.
- `TrafficTracker.log`: rotating diagnostics.

Without `portable.flag`, the fallback is `%LOCALAPPDATA%\TrafficTracker`. The data location comes from the executable's path, including when started from `C:\Windows\System32`. Keep the executable in a writable folder. The build leaves `portable.flag` and `TrafficTracker-data` in place. Back up or move the entire data folder only after exiting the app. No network uploads or telemetry are performed. Existing history in `%LOCALAPPDATA%\TrafficTracker` is not moved automatically.

## Start at Windows sign-in

Choose one method. TrafficTracker does not create startup entries itself.

**Startup folder shortcut (adapter totals only):** Press Win+R, enter `shell:startup`, and create a shortcut there. Set its **Target** to `"C:\path\to\TrafficTracker-v1.1.exe" /Q "/C:TrackerRuntime.exe boot.py --tray"`. Sign out and back in to check the tray. This normal-user start does not prompt for administrator rights; application tracking is off and the UI explains that adapter totals continue.

**Task Scheduler (app tracking):** Open Task Scheduler → **Create Task**. On **General**, name it `TrafficTracker`, choose **Run only when user is logged on**, and check **Run with highest privileges**. On **Triggers**, add **At log on** for your account. On **Actions**, choose **Start a program**. Enter the full path of `TrafficTracker-v1.1.exe` in **Program/script** and `/Q "/C:TrackerRuntime.exe boot.py --tray"` in **Add arguments**. Save the task. At the next sign-in it starts elevated without a UAC prompt, enabling app tracking. Windows may ask for credentials when you create the task. Use just one of these methods to avoid a duplicate start.

## Read-only JSON report

With Python 3.12 installed for the reporting program, run `python tools\report.py` from this project, or `python tools\report.py --data-dir "C:\path\to\TrafficTracker-data" --days 14`. `--data-dir` defaults to the portable data folder beside this project's `dist`; `--days` adds a calendar-day period (1–365). The script opens `traffic.sqlite3` using SQLite `mode=ro`, including while TrafficTracker is writing in WAL mode. It emits JSON to standard output and makes no database changes.

The report includes uploaded, downloaded and total bytes for each adapter and the **current** IPv4 default-route adapter for today, yesterday, last 7 days, last 30 days and the requested day count. It also includes the top 15 apps for today and last 7 days and the stored time span. If the default route changed during the period, its column reflects the adapter that is default **now**; choose a named adapter for stable history. App totals cover all interfaces and follow the measurement boundaries above.

## Build and verify

The offline build uses Python 3.12 x64, psutil 7.2.2, and Windows' built-in IExpress/MakeCab. Pillow is only used by the development icon/screenshot helpers, not by the shipped app.

```powershell
python -m unittest discover -s tests -v
python src\main.py --data-dir build\smoke --headless-seconds 4 --report build\smoke.json
python src\main.py --data-dir build\ui --ui-test build\ui.json
python tools\build.py
```

`dist\build-manifest.json` records the executable size and SHA-256. Runtime license notices are in `THIRD_PARTY_NOTICES.txt`. See `VALIDATION.md` for actual validation and remaining platform limitations.

Implementation: `src/etw.py` owns a unique real-time ETW session, decodes the payload PID and TCP/UDP IPv4/IPv6 event prefixes; `collector.py` samples adapter counters and writes minute aggregates; `model.py` provides SQLite persistence and queries; `ui.py` renders the desktop UI; `winhelpers.py` integrates the Windows tray, icons and elevation. Collection and database writes run on a worker thread. Memory for pending endpoints and live charts is bounded.

Microsoft API references:

- https://learn.microsoft.com/en-us/windows/win32/api/evntrace/ns-evntrace-event_trace_logfilew
- https://learn.microsoft.com/en-us/windows/win32/api/evntrace/nf-evntrace-opentracew
- https://learn.microsoft.com/en-us/windows/win32/etw/tcpip
- https://learn.microsoft.com/en-us/windows/win32/etw/udpip
