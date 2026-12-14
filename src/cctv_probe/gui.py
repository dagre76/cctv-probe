"""A small window for field tests: camera address, credentials, two buttons.

It uses only tkinter (part of Python), runs the same code as the command line
and opens the HTML report in the browser when a test ends.
"""

from __future__ import annotations

import io
import locale
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk

from rich.console import Console

from cctv_probe import __version__
from cctv_probe.diagnostics import log_path, reports_dir, setup_logging
from cctv_probe.ingest.reader import apply_credentials, mask_url

log = logging.getLogger("cctv_probe.gui")

# Main / sub stream paths of common brands. "{ch}" is the channel number.
BRANDS = {
    "Hikvision / HiLook": ("/Streaming/Channels/{ch}01", "/Streaming/Channels/{ch}02"),
    "Dahua / Imou": ("/cam/realmonitor?channel={ch}&subtype=0", "/cam/realmonitor?channel={ch}&subtype=1"),
    "Axis": ("/axis-media/media.amp", "/axis-media/media.amp?resolution=640x360"),
    "Uniview": ("/media/video1", "/media/video2"),
    "ONVIF / other": ("/", "/"),
}
TEST_CAMERA = "rtsp://127.0.0.1:{port}/cam"

T = {
    "it": {
        "title": "CCTV Probe",
        "camera": "Telecamera",
        "ip": "Indirizzo IP",
        "port": "Porta",
        "brand": "Marca",
        "stream": "Flusso",
        "main": "Principale",
        "sub": "Secondario",
        "channel": "Canale",
        "url": "Indirizzo RTSP",
        "user": "Utente",
        "password": "Password",
        "transport": "Trasporto",
        "audit_box": "Analisi del flusso (non disturba la telecamera)",
        "seconds": "Durata (s)",
        "audit_btn": "Analizza flusso",
        "bench_box": "Banco prova: quanti client regge",
        "max_clients": "Client massimi",
        "step": "Secondi per gradino",
        "bench_btn": "Avvia banco prova",
        "test_cam": "Usa telecamera di prova",
        "stop": "Ferma",
        "open_folder": "Apri cartella report",
        "open_log": "Apri registro",
        "log": "Avanzamento",
        "ready": "Pronto. Inserisci l'indirizzo della telecamera.",
        "need_url": "Inserisci l'indirizzo IP o l'indirizzo RTSP della telecamera.",
        "bench_warn": (
            "Il banco prova mette apposta sotto sforzo la telecamera.\n\n"
            "Mentre è in corso la registrazione sull'NVR può perdere qualità o fotogrammi. "
            "Usalo su una telecamera di prova, prima della consegna o in una finestra di manutenzione.\n\n"
            "La prova si ferma da sola al primo degrado e chiude tutte le sessioni che apre.\n\nAvviare?"
        ),
        "running": "Prova in corso...",
        "stopping": "Arresto in corso: chiudo le sessioni...",
        "done": "Fatto. Report: {path}",
        "failed": "Errore: {err}",
        "test_cam_on": "Telecamera di prova attiva su {url} (degrada oltre 3 spettatori, massimo 6 sessioni).",
        "test_cam_wait": "Avvio la telecamera di prova (qualche secondo)...",
        "reports": "I report vengono salvati in {path}",
    },
    "en": {
        "title": "CCTV Probe",
        "camera": "Camera",
        "ip": "IP address",
        "port": "Port",
        "brand": "Brand",
        "stream": "Stream",
        "main": "Main",
        "sub": "Sub",
        "channel": "Channel",
        "url": "RTSP address",
        "user": "User",
        "password": "Password",
        "transport": "Transport",
        "audit_box": "Stream audit (does not disturb the camera)",
        "seconds": "Duration (s)",
        "audit_btn": "Audit stream",
        "bench_box": "Load bench: how many clients it serves",
        "max_clients": "Max clients",
        "step": "Seconds per step",
        "bench_btn": "Start load bench",
        "test_cam": "Use test camera",
        "stop": "Stop",
        "open_folder": "Open reports folder",
        "open_log": "Open log",
        "log": "Progress",
        "ready": "Ready. Enter the camera address.",
        "need_url": "Enter the camera IP address or RTSP address.",
        "bench_warn": (
            "The load bench pushes the camera to its limit on purpose.\n\n"
            "While it runs, recording on the NVR can lose quality or frames. "
            "Use it on a test camera, before handover, or in a maintenance window.\n\n"
            "The test stops by itself at the first degradation and closes every session it opened.\n\nStart?"
        ),
        "running": "Test running...",
        "stopping": "Stopping: closing the sessions...",
        "done": "Done. Report: {path}",
        "failed": "Error: {err}",
        "test_cam_on": "Test camera running at {url} (degrades above 3 viewers, 6 sessions max).",
        "test_cam_wait": "Starting the test camera (a few seconds)...",
        "reports": "Reports are saved in {path}",
    },
}


def ui_language() -> str:
    try:
        loc = (locale.getlocale()[0] or "") + (os.environ.get("LANG") or "")
    except Exception:
        loc = ""
    if sys.platform == "win32":
        try:
            import ctypes

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            if lang_id & 0x3FF == 0x10:  # LANG_ITALIAN
                return "it"
        except Exception:
            pass
    return "it" if loc.lower().startswith("it") or "italian" in loc.lower() else "en"


def build_url(ip: str, port: str, brand: str, sub: bool, channel: str) -> str:
    ip = ip.strip()
    if not ip:
        return ""
    if ip.lower().startswith("rtsp://"):
        return ip
    paths = BRANDS.get(brand, BRANDS["ONVIF / other"])
    path = paths[1 if sub else 0].format(ch=(channel.strip() or "1"))
    host = ip if not port.strip() or port.strip() == "554" else f"{ip}:{port.strip()}"
    return f"rtsp://{host}{path}"


class App:
    def __init__(self, root: tk.Tk, lang: str | None = None):
        self.root = root
        try:
            setup_logging()
        except OSError:
            pass  # a read-only Documents folder must not stop the window
        self.lang = lang or ui_language()
        self.t = T[self.lang]
        self.q: queue.Queue[tuple[str, object]] = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.fakecam = None
        root.title(f"{self.t['title']} {__version__}")
        root.minsize(760, 620)
        self._build()
        self._log(self.t["ready"])
        self._log(self.t["reports"].format(path=reports_dir()))
        root.after(100, self._poll)
        root.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        t = self.t
        pad = {"padx": 6, "pady": 4}
        main = ttk.Frame(self.root, padding=10)
        main.pack(fill="both", expand=True)

        cam = ttk.LabelFrame(main, text=t["camera"], padding=8)
        cam.pack(fill="x")
        self.ip = tk.StringVar()
        self.port = tk.StringVar(value="554")
        self.brand = tk.StringVar(value="Hikvision / HiLook")
        self.sub = tk.BooleanVar(value=False)
        self.channel = tk.StringVar(value="1")
        self.url = tk.StringVar()
        self.user = tk.StringVar(value=os.environ.get("CCTV_USER", ""))
        self.password = tk.StringVar()
        self.transport = tk.StringVar(value="tcp")

        ttk.Label(cam, text=t["ip"]).grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(cam, textvariable=self.ip, width=22).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(cam, text=t["port"]).grid(row=0, column=2, sticky="e", **pad)
        ttk.Entry(cam, textvariable=self.port, width=6).grid(row=0, column=3, sticky="w", **pad)
        ttk.Label(cam, text=t["brand"]).grid(row=0, column=4, sticky="e", **pad)
        ttk.Combobox(cam, textvariable=self.brand, values=list(BRANDS), state="readonly", width=20).grid(
            row=0, column=5, sticky="w", **pad
        )

        ttk.Label(cam, text=t["stream"]).grid(row=1, column=0, sticky="w", **pad)
        sf = ttk.Frame(cam)
        sf.grid(row=1, column=1, columnspan=3, sticky="w")
        ttk.Radiobutton(sf, text=t["main"], variable=self.sub, value=False).pack(side="left")
        ttk.Radiobutton(sf, text=t["sub"], variable=self.sub, value=True).pack(side="left", padx=8)
        ttk.Label(cam, text=t["channel"]).grid(row=1, column=4, sticky="e", **pad)
        ttk.Entry(cam, textvariable=self.channel, width=4).grid(row=1, column=5, sticky="w", **pad)

        ttk.Label(cam, text=t["url"]).grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(cam, textvariable=self.url, width=70).grid(row=2, column=1, columnspan=5, sticky="we", **pad)

        ttk.Label(cam, text=t["user"]).grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(cam, textvariable=self.user, width=22).grid(row=3, column=1, sticky="w", **pad)
        ttk.Label(cam, text=t["password"]).grid(row=3, column=2, sticky="e", **pad)
        ttk.Entry(cam, textvariable=self.password, show="•", width=22).grid(
            row=3, column=3, columnspan=2, sticky="w", **pad
        )
        tf = ttk.Frame(cam)
        tf.grid(row=3, column=5, sticky="w")
        ttk.Label(tf, text=t["transport"]).pack(side="left")
        ttk.Combobox(tf, textvariable=self.transport, values=["tcp", "udp"], state="readonly", width=5).pack(
            side="left", padx=4
        )
        cam.columnconfigure(5, weight=1)
        for var in (self.ip, self.port, self.brand, self.sub, self.channel):
            var.trace_add("write", lambda *_: self._refresh_url())

        boxes = ttk.Frame(main)
        boxes.pack(fill="x", pady=(10, 0))
        audit = ttk.LabelFrame(boxes, text=t["audit_box"], padding=8)
        audit.pack(side="left", fill="both", expand=True, padx=(0, 5))
        self.duration = tk.IntVar(value=30)
        ttk.Label(audit, text=t["seconds"]).grid(row=0, column=0, sticky="w", **pad)
        ttk.Spinbox(audit, from_=5, to=300, increment=5, textvariable=self.duration, width=6).grid(
            row=0, column=1, sticky="w", **pad
        )
        self.audit_btn = ttk.Button(audit, text=t["audit_btn"], command=self.start_audit)
        self.audit_btn.grid(row=1, column=0, columnspan=2, sticky="we", **pad)

        bench = ttk.LabelFrame(boxes, text=t["bench_box"], padding=8)
        bench.pack(side="left", fill="both", expand=True, padx=(5, 0))
        self.max_clients = tk.IntVar(value=8)
        self.step = tk.IntVar(value=15)
        ttk.Label(bench, text=t["max_clients"]).grid(row=0, column=0, sticky="w", **pad)
        ttk.Spinbox(bench, from_=1, to=32, textvariable=self.max_clients, width=6).grid(
            row=0, column=1, sticky="w", **pad
        )
        ttk.Label(bench, text=t["step"]).grid(row=0, column=2, sticky="w", **pad)
        ttk.Spinbox(bench, from_=5, to=120, increment=5, textvariable=self.step, width=6).grid(
            row=0, column=3, sticky="w", **pad
        )
        self.bench_btn = ttk.Button(bench, text=t["bench_btn"], command=self.start_bench)
        self.bench_btn.grid(row=1, column=0, columnspan=4, sticky="we", **pad)

        bar = ttk.Frame(main)
        bar.pack(fill="x", pady=8)
        self.test_btn = ttk.Button(bar, text=t["test_cam"], command=self.start_test_camera)
        self.test_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text=t["stop"], command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        ttk.Button(bar, text=t["open_folder"], command=lambda: open_path(reports_dir())).pack(side="right")
        ttk.Button(bar, text=t["open_log"], command=self.open_log).pack(side="right", padx=6)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=160)
        self.progress.pack(side="right", padx=8)

        logf = ttk.LabelFrame(main, text=t["log"], padding=4)
        logf.pack(fill="both", expand=True)
        self.log = scrolledtext.ScrolledText(
            logf, height=16, font=("Consolas", 9) if sys.platform == "win32" else ("Monospace", 9)
        )
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

    # ------------------------------------------------------------------ helpers
    def _refresh_url(self) -> None:
        if self.ip.get().strip().lower().startswith("rtsp://"):
            self.url.set(self.ip.get().strip())
            return
        self.url.set(build_url(self.ip.get(), self.port.get(), self.brand.get(), self.sub.get(), self.channel.get()))

    def _log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._log(str(payload))
                elif kind == "done":
                    self._busy(False)
                    if payload:
                        self._log(self.t["done"].format(path=payload))
                        webbrowser.open(Path(str(payload)).resolve().as_uri())
                elif kind == "error":
                    self._busy(False)
                    self._log(self.t["failed"].format(err=payload))
                elif kind == "testcam":
                    self.ip.set(str(payload))
                    self.user.set("")
                    self.password.set("")
                    self.test_btn.configure(state="disabled")
                    self._log(self.t["test_cam_on"].format(url=payload))
        except queue.Empty:
            pass
        self.root.after(150, self._poll)

    def _busy(self, on: bool) -> None:
        for b in (self.audit_btn, self.bench_btn):
            b.configure(state="disabled" if on else "normal")
        self.stop_btn.configure(state="normal" if on else "disabled")
        if on:
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress["value"] = 0

    def _target(self) -> str | None:
        url = self.url.get().strip()
        if not url:
            messagebox.showwarning(self.t["title"], self.t["need_url"])
            return None
        return apply_credentials(url, user=self.user.get().strip() or None, password=self.password.get() or None)

    def _run(self, job: Callable[[], Path | None]) -> None:
        self.cancel.clear()
        self._busy(True)
        self.q.put(("log", "—" * 60))
        self.q.put(("log", self.t["running"]))

        def wrapped():
            try:
                self.q.put(("done", job()))
            except Exception as exc:  # shown in the window, never raised in the UI thread
                log.exception("test failed")
                self.q.put(("error", f"{type(exc).__name__}: {exc}"))

        self.worker = threading.Thread(target=wrapped, daemon=True)
        self.worker.start()

    def _console(self) -> tuple[Console, io.StringIO]:
        buf = io.StringIO()
        return Console(file=buf, width=92, color_system=None, force_terminal=False, highlight=False), buf

    # ------------------------------------------------------------------ actions
    def start_audit(self) -> None:
        target = self._target()
        if not target:
            return
        duration = max(5, int(self.duration.get() or 30))
        transport = self.transport.get()
        log.info(
            "GUI audit: brand=%s sub=%s channel=%s url=%s duration=%s transport=%s",
            self.brand.get(),
            self.sub.get(),
            self.channel.get(),
            mask_url(target),
            duration,
            transport,
        )

        def job() -> Path:
            from cctv_probe.core.auditor import run_audit
            from cctv_probe.reporting.console import print_audit_report
            from cctv_probe.reporting.exporter import export_html, export_json

            self.q.put(("log", f"{mask_url(target)} · {duration} s"))
            report = run_audit(source=target, duration=duration, transport=transport)
            con, buf = self._console()
            print_audit_report(report, console=con)
            self.q.put(("log", buf.getvalue()))
            stem = reports_dir() / f"audit-{datetime.now():%Y%m%d-%H%M%S}"
            export_json(report, stem.with_suffix(".json"))
            export_html(report, stem.with_suffix(".html"))
            return stem.with_suffix(".html")

        self._run(job)

    def start_bench(self) -> None:
        target = self._target()
        if not target or not messagebox.askyesno(self.t["title"], self.t["bench_warn"], icon="warning"):
            return
        n = max(1, min(32, int(self.max_clients.get() or 8)))
        step = max(5, int(self.step.get() or 15))
        transport = self.transport.get()
        log.info(
            "GUI bench: brand=%s sub=%s channel=%s url=%s max_clients=%s step=%s transport=%s",
            self.brand.get(),
            self.sub.get(),
            self.channel.get(),
            mask_url(target),
            n,
            step,
            transport,
        )

        def sleep(sec: float) -> None:
            end = time.monotonic() + sec
            while time.monotonic() < end:
                if self.cancel.is_set():
                    raise KeyboardInterrupt  # run_bench closes every session and returns
                time.sleep(0.1)

        def on_step(s) -> None:
            from cctv_probe.bench.report import _tr_reason

            tag = "OK" if not s.degraded else "; ".join(_tr_reason(r, self.lang) for r in s.reasons)
            ttff = "-" if s.ttff_sec is None else f"{s.ttff_sec:.2f} s"
            miss = "persi" if self.lang == "it" else "lost"
            self.q.put(
                (
                    "log",
                    f"  +{s.clients} client · {s.fps:5.1f} fps · {miss} {s.skipped_pct:4.1f}% · "
                    f"{s.bitrate_mbps:5.2f} Mbps · bpp {s.bits_per_pixel:.3f} · {ttff} → {tag}",
                )
            )

        def job() -> Path:
            from cctv_probe.bench.report import export_bench, verdict
            from cctv_probe.bench.runner import run_bench

            self.q.put(("log", f"{mask_url(target)} · max {n} · {step} s"))
            report = run_bench(
                target, max_clients=n, step_seconds=step, transport=transport, on_step=on_step, sleep=sleep
            )
            self.q.put(("log", verdict(report, self.lang)))
            stem = reports_dir() / f"bench-{datetime.now():%Y%m%d-%H%M%S}"
            export_bench(report, stem.with_suffix(".html"), stem.with_suffix(".json"), self.lang)
            return stem.with_suffix(".html")

        self._run(job)

    def start_test_camera(self) -> None:
        if self.fakecam is not None:
            return
        self.test_btn.configure(state="disabled")
        self._log(self.t["test_cam_wait"])

        def job():
            from cctv_probe.fakecam.server import FakeCamera

            try:
                cam = FakeCamera(port=8554, max_sessions=6, degrade_after=3).start()
            except OSError:
                cam = FakeCamera(port=0, max_sessions=6, degrade_after=3).start()
            self.fakecam = cam
            self.q.put(("testcam", cam.url))

        threading.Thread(target=lambda: self._safe(job), daemon=True).start()

    def _safe(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception as exc:
            log.exception("background task failed")
            self.q.put(("error", f"{type(exc).__name__}: {exc}"))

    def open_log(self) -> None:
        path = log_path()
        if path and path.exists():
            open_path(path)
        else:
            open_path(reports_dir())

    def stop(self) -> None:
        log.info("GUI: stop pressed")
        self.cancel.set()
        self._log(self.t["stopping"])

    def _close(self) -> None:
        self.cancel.set()
        if self.fakecam is not None:
            try:
                self.fakecam.stop()
            except Exception:
                pass
        self.root.destroy()


def open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 (opens Explorer on the reports folder)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _set_icon(root: tk.Tk) -> None:
    assets = Path(getattr(sys, "_MEIPASS", "")) / "cctv_probe" / "assets"
    if not assets.is_dir():
        assets = Path(__file__).resolve().parent / "assets"
    try:
        if sys.platform == "win32":
            root.iconbitmap(default=str(assets / "icon.ico"))
        else:
            root.iconphoto(True, tk.PhotoImage(file=str(assets / "icon.png")))
    except (tk.TclError, OSError):
        pass


def _set_fonts(root: tk.Tk) -> None:
    """Technical typefaces where available (Bahnschrift ships with Windows 10/11)."""
    from tkinter import font as tkfont

    families = set(tkfont.families(root))
    for fam in ("Bahnschrift", "DIN Alternate", "Barlow", "DejaVu Sans Condensed"):
        if fam in families:
            for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont"):
                try:
                    tkfont.nametofont(name).configure(family=fam, size=10)
                except tk.TclError:
                    pass
            break


def main(argv: list | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if "--selftest" in argv:
        # Used by the Windows build check: report the outcome in a file, since a window app has no console.
        log = Path(os.environ.get("CCTV_SELFTEST_LOG", "selftest.log"))
        try:
            _main(argv)
            log.write_text("ok\n", encoding="utf-8")
        except BaseException:
            import traceback

            log.write_text(traceback.format_exc(), encoding="utf-8")
            raise
        return
    _main(argv)


def _main(argv: list) -> None:
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("vista" if sys.platform == "win32" else "clam")
    except tk.TclError:
        pass
    _set_icon(root)
    _set_fonts(root)
    lang = "en" if "--en" in argv else ("it" if "--it" in argv else None)
    App(root, lang)
    if "--selftest" in argv:  # used by CI: build the window, then close it
        root.after(800, root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
