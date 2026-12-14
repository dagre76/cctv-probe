# Changelog

## 0.3.6 — 2026-12-14

- Italian wording: the load test is called "benchmark" (was "banco prova") in the window, the reports and the README.

## 0.3.5 — 2026-12-14

- Bench report: the outcome tag says "Limit: N sessions, no degradation" when the camera reaches its session
  limit; stop reasons speak of the measuring client. Example report in the README from a real Axis test.

## 0.3.4 — 2026-12-14

### Security
- An RTSP error message from FFmpeg could carry the camera address with user and password into the JSON and
  HTML bench reports. Every report, error and window message is now masked (`rtsp://***:***@...`) before it is
  written. If you ran 0.3.3, do not share bench reports that contain errors, and consider changing the password.

### Fixed
- A camera that refuses one more session (RTSP 4xx/5xx) while the recorded stream is fine has reached its
  **session limit**: it is now reported as such (e.g. "limit of 20 simultaneous sessions"), not as a degradation.
  Found on an Axis P3374-V, which serves 20 sessions without any loss and refuses the 21st.

### New
- Up to 64 clients (was 32). The bench warns when the total traffic to the PC exceeds about 300 Mbps, since the
  limit may then be the network or the PC rather than the camera.
- Stream audit warnings: very short GOP, almost empty inter frames (lens covered, dark or uniform picture),
  uneven cadence from a 30 Hz sensor at 25 fps with the advice to use the 50/25 Hz capture mode.
- Bench: a note when the stream is very light (still or covered scene), since the camera then works less than
  in real use.
- Clear message for RTSP 401: wrong credentials, or wrong brand and stream path.

## 0.3.3 — 2026-12-14

### New
- **Fast ramp**: *Start clients* in the window, `--start N` on the command line. The first N clients are opened
  together and measuring starts there, so a camera expected to saturate around 15 clients is tested in minutes.
- Window app: language selector (Italiano / English, remembered), a **?** next to every field and test with a
  short explanation (measuring client, steps, lost frames, bpp, degradation thresholds), and an
  *About and licences* window.
- Licences: `cctv-probe licenses` lists the MIT licence of the program and every third-party component with its
  licence (PyAV, FFmpeg, Python, Tcl/Tk, Rich, Pydantic, Jinja2...). The Windows zip now includes
  `THIRD-PARTY-LICENSES.txt` with the full licence texts.

## 0.3.2 — 2026-12-14

### Fixed
- Missing frames are now counted over the whole camera time span. A camera that takes 25 fps from a 30 Hz
  sensor (timestamps 33/33/33/33/67 ms) was reported with a constant 16.6 % of missing frames; it now shows 0 %.
  Found on an Axis P3374-V in 60 Hz capture mode.

### New
- The bench notes when the sensor runs faster than the stream and frames are dropped on a regular cadence
  (slightly uneven motion), and suggests the 50/25 Hz capture mode on 50 Hz mains.
- "Witness" renamed to "measuring client" in reports and README; the verdict states the total number of
  simultaneous streams. The window app labels the missing-frames column.

## 0.3.1 — 2026-12-13

### New
- Technical log `cctv-probe.log` in `Documents/cctv-probe`: program and library versions, every connection
  (time, codec, resolution, errors), every bench step and every failure with its cause. Camera passwords are
  never written: RTSP addresses are masked. *Open log* button in the window; `--log-dir` and `--no-log` options
  on the command line.

## 0.3.0 — 2026-12-13

### New
- Window app for field tests (`cctv-probe gui`, `cctv-probe-gui`): IP, brand presets (Hikvision, Dahua, Axis,
  Uniview), main/sub stream, credentials, stream audit, load bench with confirmation and *Stop*, built-in test
  camera button. Reports open in the browser and are saved in `Documents/cctv-probe`. Italian or English, from
  the system language.
- Windows programs built automatically on every release: `CCTV-Probe.exe` (window) and `cctv-probe-cli.exe`
  (command line), no Python needed. Each build is tested against the built-in test camera.
- New look for the HTML reports: a printable test report with a document number, boxed fields, instrument-style
  charts and technical typefaces (Bahnschrift on Windows).

### Fixed
- On old Windows consoles some symbols made the command-line program stop during the load bench.

## 0.2.0 — 2026-12-13

First public release.

### New
- `bench`: how many extra viewers a camera serves before the recording stream degrades. Witness session,
  one viewer added per step, degradation rules (frame rate, missing frames, bitrate, bits per pixel, pauses,
  time to image, refused sessions), autostop at the first degradation, HTML/JSON reports in English or Italian.
- `fakecam`: local RTSP test camera with a session limit and simulated overload, used by the tests.
- Credentials from `CCTV_USER` / `CCTV_PASSWORD` or `--ask-password`, never on the command line.
- Container metadata check: files re-muxed with FFmpeg (`Lavf…`) or HandBrake are reported.

### Fixed (from the 0.1.0 prototype)
- Live frame rate was computed on arrival times; FFmpeg hands over buffered frames in a burst at start, which
  inflated the rate (34 fps on a 25 fps camera). It is now measured on the camera clock.
- The start-up burst also produced a false micro-burst peak: the first second of a live capture is now ignored
  for network statistics.
- B-frames were reported whenever pts differed from dts. A constant offset is normal in MP4 exports; B-frames
  are now detected from reordering only.
- Micro-bursts are reported only for live streams: a file has no network timing.
- H.265 CRA pictures were counted as IDR, shortening the measured GOP.
- `Lavf` was searched in SEI, where FFmpeg does not write it; it is now read from the container metadata.
- FFmpeg's `nobuffer` flag discarded the first frames received during stream analysis.

### Removed
- `saturate`, replaced by `bench` (safer: it measures the recording stream and stops by itself).
