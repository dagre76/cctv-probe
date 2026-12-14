# cctv-probe

**How many viewers can your IP camera really serve before the recording degrades?**
And what does its stream really carry?

`cctv-probe` is a small open-source command-line tool for people who design, install and commission
video surveillance systems. It answers two questions that datasheets do not:

| Command | Question it answers |
|---|---|
| `cctv-probe bench` | How many extra viewers (VMS clients, apps, analytics) can this camera serve before the stream that goes to the recorder loses frames, quality or responsiveness, and *how* does it degrade? |
| `cctv-probe audit` | What does the stream or the exported clip actually contain: real frame rate, real GOP, B-frames, bitrate and micro-bursts, SEI messages, Axis Signed Video, traces of software re-encoding? |

Everything is **demux-only**: the tool reads the compressed stream and never decodes pictures, so a laptop
can run many sessions at once. No FFmpeg install, no drivers: everything comes with `pip`.

![Example bench report](docs/bench-example.png)

## Download for Windows (no Python needed)

Get **`CCTV-Probe-windows.zip`** from the [latest release](https://github.com/dagre76/cctv-probe/releases/latest)
and unzip it. Inside:

* **`CCTV-Probe.exe`**: a small window for field tests. Enter the camera IP, pick the brand, type user and
  password, then press *Audit stream* or *Start load bench*. The HTML report opens in the browser when the test
  ends and is saved in `Documents\cctv-probe`. The *Use test camera* button starts the built-in test camera,
  to try everything without hardware.
* **`cctv-probe-cli.exe`**: the same tool from the command line (`cctv-probe-cli.exe --help`).

Windows may warn that the program comes from an unknown publisher (it is not code-signed): choose
*More info → Run anyway*, or build it yourself from the source.

## Install with Python

Python 3.10 or newer, on Windows, macOS or Linux:

```bash
pip install git+https://github.com/dagre76/cctv-probe.git
cctv-probe --help
```

## Camera credentials

Do not type passwords on the command line: they end up in the shell history and in the process list.
Use environment variables, or let the tool ask:

```bash
# Linux / macOS
export CCTV_USER=admin
export CCTV_PASSWORD='...'
# Windows PowerShell
$env:CCTV_USER="admin"; $env:CCTV_PASSWORD="..."

cctv-probe audit rtsp://192.168.1.50/axis-media/media.amp          # uses the variables
cctv-probe audit rtsp://192.168.1.50/... --user admin --ask-password  # asks for the password
```

Credentials are always masked (`rtsp://***:***@...`) in the console and in every report.

## Technical log

Every run appends to `cctv-probe.log` in `Documents/cctv-probe` (rotating, 2 MB × 4): program and library
versions, each connection with timing, codec and resolution, each bench step, and the cause of every failure.
Camera passwords are never written. When a test on a real system goes wrong, the log and the JSON report are what
to send for support. `--log-dir` changes the folder, `--no-log` turns it off.

## The window (`cctv-probe gui`)

`cctv-probe gui` (or `cctv-probe-gui`, or `CCTV-Probe.exe` on Windows) opens the same tests in a window:
camera address built from IP, brand, main/sub stream and channel (Hikvision, Dahua, Axis, Uniview, or any RTSP
address), user and password fields, stream audit, load bench with a confirmation and a *Stop* button, and a
test-camera button. The interface follows the system language (Italian or English).

## `bench`: how many viewers before it degrades

```bash
cctv-probe bench rtsp://192.168.1.50/stream1 --max-clients 8 --html bench.html --lang en
```

How it works:

1. A **measuring client** opens first and plays the part of the recorder. It is measured for the whole test.
2. The tool measures a **baseline** with the measuring client alone.
3. It adds **one viewer at a time**. After each one it measures the measuring client again for `--step` seconds
   (default 15) and opens a short extra session to time how long a new viewer waits for a picture.
   With `--start N` the first N viewers are opened together and measuring starts there (fast ramp: if you
   expect saturation around 15 clients, `--start 10 --max-clients 20 --step 5` takes about two minutes).
4. A step counts as **degraded** when, compared with the baseline:

   | Signal | Threshold | What it means |
   |---|---|---|
   | frame rate | −10 % | the encoder cannot keep up |
   | missing frames | +1 point | the camera skipped frames (over TCP nothing is lost on the network) |
   | bitrate | −15 % | silent throttling to stay within the encoder budget |
   | bits per pixel | −15 % | compression tightened: lower picture quality |
   | longest pause | > 500 ms (or 3× baseline) | visible freezes |
   | time to image | ×2 and +1 s | operators wait longer when they switch to the camera |
   | session refused | – | the camera reached its session limit |

5. **Autostop**: at the first degradation the test stops and closes every session it opened. The camera is
   pushed to its limit for a few seconds only. `--no-autostop` keeps going (not recommended on live systems).

The output is a console table, a one-sentence verdict, and optional `--html` (charts, printable) and
`--json` reports. Example verdict:

> The camera handles 2 added clients with no effect. With 3 the recording degrades: fps −32%; missing frames
> 31.5%; bitrate −71%; quality (bits/pixel) −58%. Time to image at rest: 1.0 s.

### Use it safely

* The bench **overloads the camera on purpose**. While it runs, recording on the NVR can lose quality or frames.
  Run it on a test camera, before handover, or in a maintenance window agreed with the customer.
* The client count does not include viewers that were already connected (NVR, VMS, mobile apps).
  If the camera already serves three clients, the result is "three plus what the bench found".
* Keep the scene stable during the test: rain, darkness or a busy scene change the bitrate by themselves.
* The tool asks for confirmation before starting (`--yes` skips it, for scripts).

## `audit`: what the stream really carries

```bash
cctv-probe audit rtsp://192.168.1.50/stream1 -d 30 --html audit.html
cctv-probe audit export_from_nvr.mp4 --json audit.json
cctv-probe sei rtsp://192.168.1.50/stream1          # same audit, with SEI hex/ASCII previews
```

It reports:

* real frame rate (average and 1-second min/max) measured on the camera clock;
* real GOP length in frames and seconds;
* B-frames, detected from presentation-order reordering only;
* average bitrate, I/P-frame sizes and, **on live streams**, micro-burst peaks on 50 ms windows with the
  peak-to-average ratio (a file has no network timing, so bursts are not reported for files);
* timestamp anomalies and reception gaps;
* SEI messages by type, **Axis Signed Video** presence and GOP coverage, C2PA markers;
* traces of software re-encoding in SEI (x264, x265, libavcodec, HandBrake) and in the container
  metadata (for example `Lavf…` when a clip was re-muxed with FFmpeg).

Signed Video is detected structurally (official UUID and continuity across GOPs). The cryptographic
check of the signatures is not done here: use the vendor's verifier for that.

## `fakecam`: try it without a camera

```bash
cctv-probe fakecam --max-sessions 6 --degrade-after 3
# in another terminal
cctv-probe bench rtsp://127.0.0.1:8554/cam --yes
```

A small local RTSP server (TCP only) that streams a synthetic H.264 picture, refuses sessions beyond
`--max-sessions` and, above `--degrade-after` viewers, lowers quality and skips frames like an overloaded
encoder. It is used by the automated tests too. It is not a camera simulator for VMS testing (no ONVIF).

## Limits (v0.3)

* H.264 and H.265 over RTSP (TCP by default; UDP and multicast for `audit`). No MJPEG.
* The bench measures what a client receives. Latency from the sensor to the screen needs a visual target and is
  not measured yet.
* One stream per run. Testing main and sub streams together means running two benches.

## Development

```bash
git clone https://github.com/dagre76/cctv-probe.git && cd cctv-probe
pip install -e ".[dev]"
pytest          # includes end-to-end tests against the built-in test camera
ruff check .
```

## Italiano in breve

`cctv-probe` risponde a due domande che le schede tecniche non chiariscono:

* **`bench`**: quanti client (VMS, app, analisi video) regge davvero una telecamera prima che il flusso che va
  al registratore perda fotogrammi, qualità o reattività, e come degrada. Un "client di misura" fa la parte
  dell'NVR; il programma aggiunge un client alla volta e si **ferma da solo al primo degrado**. Report in italiano
  con `--lang it`.
* **`audit`**: cosa contiene davvero il flusso o la clip esportata: fps e GOP reali, B-frame, bitrate e
  micro-burst, messaggi SEI, Signed Video di Axis, tracce di ricodifica.

Su Windows non serve Python: scarica `CCTV-Probe-windows.zip` dalla pagina
[Releases](https://github.com/dagre76/cctv-probe/releases/latest), apri **`CCTV-Probe.exe`**, inserisci IP,
marca, utente e password e premi *Analizza flusso* o *Avvia banco prova*. Il report si apre nel browser e resta
in `Documenti\cctv-probe`. Il pulsante *Usa telecamera di prova* permette di provare tutto senza hardware.

Attenzione: la prova di carico mette apposta sotto sforzo la telecamera. Va eseguita su una telecamera di prova,
prima della consegna o in una finestra di manutenzione concordata. Le password si passano con le variabili
`CCTV_USER` / `CCTV_PASSWORD` o con `--ask-password`, mai sulla riga di comando.

## License and author

MIT. Written by David Greco, [Studio Greco Ingegneria](https://www.studiogrecoingegneria.it/).
Issues and pull requests are welcome.
