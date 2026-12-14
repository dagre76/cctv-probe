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
from cctv_probe.diagnostics import log_path, mask_secrets, reports_dir, setup_logging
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
        "start_clients": "Client iniziali",
        "auth_hint": "→ La telecamera ha rifiutato l'accesso (401): utente o password errati, oppure la marca scelta non è quella giusta e il percorso RTSP è sbagliato.",
        "intro": "Prove di flusso e di carico per telecamere IP (RTSP)",
        "about": "Informazioni e licenze",
        "full_licences": "Testi completi delle licenze",
        "close": "Chiudi",
        "results_hint": "Per ogni gradino: fps · fotogrammi persi · bitrate · bpp · tempo all'immagine → esito",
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
        "start_clients": "Start clients",
        "auth_hint": "→ The camera refused access (401): wrong user or password, or the brand chosen is not the right one and the RTSP path is wrong.",
        "intro": "Stream and load tests for IP cameras (RTSP)",
        "about": "About and licences",
        "full_licences": "Full licence texts",
        "close": "Close",
        "results_hint": "Each step: fps · lost frames · bitrate · bpp · time to image → outcome",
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

LANG_NAMES = {"it": "Italiano", "en": "English"}

HELP = {
    "it": {
        "ip": "Indirizzo IP della telecamera, per esempio 192.168.1.64.\n\nPuoi anche incollare qui un indirizzo rtsp:// completo: in quel caso marca, porta e canale vengono ignorati.",
        "port": "Porta RTSP della telecamera. Quasi sempre 554.",
        "brand": "Serve solo a comporre il percorso RTSP tipico della marca.\n\nSe la tua marca non c'è, scegli \"ONVIF / other\" e scrivi l'indirizzo RTSP completo nel campo sotto.",
        "stream": "Principale: il flusso ad alta risoluzione, di solito quello che l'NVR registra.\n\nSecondario: il flusso ridotto usato per anteprime, app e mosaici.",
        "channel": "Numero del canale: 1 per una telecamera singola, oppure il canale di un NVR o di un encoder.",
        "url": "L'indirizzo completo che il programma aprirà. Si compila da solo da IP, marca, flusso e canale; puoi correggerlo a mano.",
        "credentials": "Utente e password della telecamera.\n\nNon vengono salvati da nessuna parte: nei report e nel registro l'indirizzo compare sempre come rtsp://***:***@...",
        "transport": "TCP (consigliato): il video viaggia dentro la connessione RTSP e in rete non si perde nulla, quindi ogni fotogramma perso è della telecamera.\n\nUDP: come fanno alcuni NVR. I pacchetti persi in rete si confondono con i difetti della telecamera.",
        "audit": "ANALISI DEL FLUSSO\n\nIl programma si collega una sola volta e ascolta il flusso per i secondi indicati. Misura: fps reali, GOP (ogni quanti fotogrammi arriva un fotogramma chiave), B-frame, bitrate e picchi, messaggi SEI, firma digitale Axis, segni di ricodifica.\n\nNon mette sotto sforzo la telecamera: è come un normale spettatore.",
        "bench": "BANCO PROVA DI CARICO\n\nMisura quanti client contemporanei (NVR, VMS, app, analisi video) la telecamera regge prima che il flusso peggiori.\n\nIl programma apre prima il CLIENT DI MISURA: una connessione che resta aperta per tutta la prova e fa la parte dell'NVR. Tutte le misure si fanno su di lui. Poi aggiunge un client alla volta: gli altri client servono solo a caricare la telecamera.\n\nLa prova si ferma da sola al primo degrado e chiude tutte le connessioni. Il conteggio non include eventuali NVR o VMS già collegati.",
        "start_clients": "Quanti client aprire subito, tutti insieme, prima della prima misura.\n\nCon 1 la prova sale un client alla volta da zero. Se sai già che la telecamera regge per esempio 10 client, metti 10: la prova parte da lì e arriva prima alla zona critica.",
        "max_clients": "Quanti client aggiungere al massimo, oltre al client di misura (limite 64).\n\nMettilo un po' sopra il valore che ti aspetti, così vedi anche il punto in cui la telecamera cede.",
        "step": "Per quanti secondi misurare a ogni gradino, cioè dopo ogni client aggiunto.\n\nPiù lungo: misura più stabile, prova più lunga. 5 secondi bastano per fps, fotogrammi persi e pause; per il bitrate meglio 10-15.",
        "test_cam": "Avvia una telecamera finta su questo PC (rtsp://127.0.0.1:8554/cam) per provare il programma senza toccare un impianto.\n\nPeggiora apposta oltre 3 spettatori e accetta al massimo 6 sessioni.",
        "results": "COME LEGGERE I RISULTATI\n\nfps: fotogrammi al secondo ricevuti dal client di misura.\npersi: fotogrammi che la telecamera non ha prodotto.\nMbps: bitrate del flusso.\nbpp: bit per pixel, indice di qualità; se scende, l'encoder sta comprimendo di più.\nUltimo valore: secondi per avere la prima immagine con una connessione nuova.\n\nC'è degrado quando, rispetto alla misura iniziale: gli fps scendono del 10%, i fotogrammi persi salgono di 1 punto, bitrate o bpp scendono del 15%, compare una pausa oltre mezzo secondo, il tempo all'immagine raddoppia, oppure la telecamera rifiuta una connessione.",
    },
    "en": {
        "ip": "Camera IP address, for example 192.168.1.64.\n\nYou can also paste a full rtsp:// address here: brand, port and channel are then ignored.",
        "port": "Camera RTSP port. Almost always 554.",
        "brand": 'Only used to build the brand\'s usual RTSP path.\n\nIf your brand is missing, pick "ONVIF / other" and type the full RTSP address below.',
        "stream": "Main: the high-resolution stream, usually the one the NVR records.\n\nSub: the reduced stream used for previews, apps and multi-view.",
        "channel": "Channel number: 1 for a single camera, or the channel of an NVR or encoder.",
        "url": "The full address the program will open. Filled in from IP, brand, stream and channel; you can edit it.",
        "credentials": "Camera user and password.\n\nThey are never saved: reports and log always show the address as rtsp://***:***@...",
        "transport": "TCP (recommended): video travels inside the RTSP connection and nothing is lost on the network, so every lost frame is the camera's.\n\nUDP: as some NVRs do. Packets lost on the network get mixed up with camera faults.",
        "audit": "STREAM AUDIT\n\nThe program connects once and listens to the stream for the given seconds. It measures real fps, GOP (how often a key frame arrives), B-frames, bitrate and bursts, SEI messages, Axis signed video, signs of re-encoding.\n\nIt does not load the camera: it behaves like a normal viewer.",
        "bench": "LOAD BENCH\n\nMeasures how many simultaneous clients (NVR, VMS, apps, video analytics) the camera serves before the stream degrades.\n\nThe program first opens the MEASURING CLIENT: one connection that stays open for the whole test and plays the part of the NVR. Every measurement is taken on it. Then it adds one client at a time: the other clients only load the camera.\n\nThe test stops by itself at the first degradation and closes every connection. The count does not include NVRs or VMSs already connected.",
        "start_clients": "How many clients to open at once, before the first measurement.\n\nWith 1 the test climbs one client at a time from zero. If you already know the camera serves, say, 10 clients, enter 10: the test starts there and reaches the critical zone sooner.",
        "max_clients": "Maximum number of clients to add on top of the measuring client (limit 64).\n\nSet it a little above what you expect, so you also see where the camera gives in.",
        "step": "How many seconds to measure at each step, i.e. after each added client.\n\nLonger: steadier measurement, longer test. 5 seconds is enough for fps, lost frames and pauses; for bitrate 10-15 is better.",
        "test_cam": "Starts a fake camera on this PC (rtsp://127.0.0.1:8554/cam) to try the program without touching a real system.\n\nIt degrades on purpose above 3 viewers and accepts at most 6 sessions.",
        "results": "HOW TO READ THE RESULTS\n\nfps: frames per second received by the measuring client.\nlost: frames the camera did not produce.\nMbps: stream bitrate.\nbpp: bits per pixel, a quality index; if it drops, the encoder is compressing harder.\nLast value: seconds to the first image for a new connection.\n\nThere is degradation when, compared with the first measurement: fps drop by 10%, lost frames rise by 1 point, bitrate or bpp drop by 15%, a pause over half a second appears, time to image doubles, or the camera refuses a connection.",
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
        self.lang = lang or load_setting("lang") or ui_language()
        if self.lang not in T:
            self.lang = "en"
        self.t = T[self.lang]
        self.q: queue.Queue[tuple[str, object]] = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.fakecam = None
        root.minsize(800, 680)
        self._make_vars()
        self._build()
        self._log(self.t["ready"])
        self._log(self.t["reports"].format(path=reports_dir()))
        root.after(100, self._poll)
        root.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------ layout
    def _make_vars(self) -> None:
        self.ip = tk.StringVar()
        self.port = tk.StringVar(value="554")
        self.brand = tk.StringVar(value="Hikvision / HiLook")
        self.sub = tk.BooleanVar(value=False)
        self.channel = tk.StringVar(value="1")
        self.url = tk.StringVar()
        self.user = tk.StringVar(value=os.environ.get("CCTV_USER", ""))
        self.password = tk.StringVar()
        self.transport = tk.StringVar(value="tcp")
        self.duration = tk.IntVar(value=30)
        self.start_clients = tk.IntVar(value=1)
        self.max_clients = tk.IntVar(value=8)
        self.step = tk.IntVar(value=15)
        self.lang_choice = tk.StringVar(value=LANG_NAMES[self.lang])
        for var in (self.ip, self.port, self.brand, self.sub, self.channel):
            var.trace_add("write", lambda *_: self._refresh_url())

    def _q(self, parent, key: str) -> tk.Label:
        """A small "?" that explains a field."""
        lbl = tk.Label(
            parent, text="?", fg="#ffffff", bg="#1f4e79", cursor="hand2", width=2, font=("Segoe UI", 8, "bold")
        )
        lbl.bind("<Button-1>", lambda _e: self._help(key))
        return lbl

    def _lab(self, parent, key: str, help_key: str | None = None) -> ttk.Frame:
        f = ttk.Frame(parent)
        ttk.Label(f, text=self.t[key]).pack(side="left")
        if help_key:
            self._q(f, help_key).pack(side="left", padx=(5, 0))
        return f

    def _help(self, key: str) -> None:
        messagebox.showinfo(f"{self.t['title']} - ?", HELP[self.lang][key], parent=self.root)

    def _build(self) -> None:
        t = self.t
        pad = {"padx": 6, "pady": 4}
        self.root.title(f"{t['title']} {__version__}")
        main = ttk.Frame(self.root, padding=10)
        main.pack(fill="both", expand=True)
        self.main = main

        top = ttk.Frame(main)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text=t["intro"]).pack(side="left")
        ttk.Button(top, text=t["about"], command=self.show_about).pack(side="right")
        lc = ttk.Combobox(
            top, textvariable=self.lang_choice, values=list(LANG_NAMES.values()), state="readonly", width=9
        )
        lc.pack(side="right", padx=6)
        lc.bind("<<ComboboxSelected>>", lambda _e: self._switch_language())
        self.lang_cb = lc

        cam = ttk.LabelFrame(main, text=t["camera"], padding=8)
        cam.pack(fill="x")
        self._lab(cam, "ip", "ip").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(cam, textvariable=self.ip, width=22).grid(row=0, column=1, sticky="w", **pad)
        self._lab(cam, "port", "port").grid(row=0, column=2, sticky="e", **pad)
        ttk.Entry(cam, textvariable=self.port, width=6).grid(row=0, column=3, sticky="w", **pad)
        self._lab(cam, "brand", "brand").grid(row=0, column=4, sticky="e", **pad)
        ttk.Combobox(cam, textvariable=self.brand, values=list(BRANDS), state="readonly", width=20).grid(
            row=0, column=5, sticky="w", **pad
        )

        self._lab(cam, "stream", "stream").grid(row=1, column=0, sticky="w", **pad)
        sf = ttk.Frame(cam)
        sf.grid(row=1, column=1, columnspan=3, sticky="w")
        ttk.Radiobutton(sf, text=t["main"], variable=self.sub, value=False).pack(side="left")
        ttk.Radiobutton(sf, text=t["sub"], variable=self.sub, value=True).pack(side="left", padx=8)
        self._lab(cam, "channel", "channel").grid(row=1, column=4, sticky="e", **pad)
        ttk.Entry(cam, textvariable=self.channel, width=4).grid(row=1, column=5, sticky="w", **pad)

        self._lab(cam, "url", "url").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(cam, textvariable=self.url, width=70).grid(row=2, column=1, columnspan=5, sticky="we", **pad)

        self._lab(cam, "user", "credentials").grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(cam, textvariable=self.user, width=22).grid(row=3, column=1, sticky="w", **pad)
        ttk.Label(cam, text=t["password"]).grid(row=3, column=2, sticky="e", **pad)
        ttk.Entry(cam, textvariable=self.password, show="•", width=22).grid(
            row=3, column=3, columnspan=2, sticky="w", **pad
        )
        tf = ttk.Frame(cam)
        tf.grid(row=3, column=5, sticky="w")
        self._lab(tf, "transport", "transport").pack(side="left")
        ttk.Combobox(tf, textvariable=self.transport, values=["tcp", "udp"], state="readonly", width=5).pack(
            side="left", padx=4
        )
        cam.columnconfigure(5, weight=1)

        boxes = ttk.Frame(main)
        boxes.pack(fill="x", pady=(10, 0))
        audit = ttk.LabelFrame(boxes, text=t["audit_box"], padding=8)
        audit.pack(side="left", fill="both", expand=True, padx=(0, 5))
        self._lab(audit, "seconds", "audit").grid(row=0, column=0, sticky="w", **pad)
        ttk.Spinbox(audit, from_=5, to=300, increment=5, textvariable=self.duration, width=6).grid(
            row=0, column=1, sticky="w", **pad
        )
        self.audit_btn = ttk.Button(audit, text=t["audit_btn"], command=self.start_audit)
        self.audit_btn.grid(row=2, column=0, columnspan=2, sticky="we", **pad)

        bench = ttk.LabelFrame(boxes, text=t["bench_box"], padding=8)
        bench.pack(side="left", fill="both", expand=True, padx=(5, 0))
        self._lab(bench, "start_clients", "start_clients").grid(row=0, column=0, sticky="w", **pad)
        ttk.Spinbox(bench, from_=1, to=64, textvariable=self.start_clients, width=5).grid(
            row=0, column=1, sticky="w", **pad
        )
        self._lab(bench, "max_clients", "max_clients").grid(row=0, column=2, sticky="w", **pad)
        ttk.Spinbox(bench, from_=1, to=64, textvariable=self.max_clients, width=5).grid(
            row=0, column=3, sticky="w", **pad
        )
        self._lab(bench, "step", "step").grid(row=1, column=0, columnspan=2, sticky="w", **pad)
        ttk.Spinbox(bench, from_=5, to=120, increment=5, textvariable=self.step, width=5).grid(
            row=1, column=3, sticky="w", **pad
        )
        bb = ttk.Frame(bench)
        bb.grid(row=2, column=0, columnspan=4, sticky="we", **pad)
        self.bench_btn = ttk.Button(bb, text=t["bench_btn"], command=self.start_bench)
        self.bench_btn.pack(side="left", fill="x", expand=True)
        self._q(bb, "bench").pack(side="left", padx=(6, 0))

        bar = ttk.Frame(main)
        bar.pack(fill="x", pady=8)
        self.test_btn = ttk.Button(bar, text=t["test_cam"], command=self.start_test_camera)
        self.test_btn.pack(side="left")
        self._q(bar, "test_cam").pack(side="left", padx=(5, 0))
        if self.fakecam is not None:
            self.test_btn.configure(state="disabled")
        self.stop_btn = ttk.Button(bar, text=t["stop"], command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        ttk.Button(bar, text=t["open_folder"], command=lambda: open_path(reports_dir())).pack(side="right")
        ttk.Button(bar, text=t["open_log"], command=self.open_log).pack(side="right", padx=6)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=140)
        self.progress.pack(side="right", padx=8)

        logf = ttk.LabelFrame(main, text=t["log"], padding=4)
        logf.pack(fill="both", expand=True)
        lh = ttk.Frame(logf)
        lh.pack(fill="x")
        ttk.Label(lh, text=t["results_hint"], foreground="#4a525c").pack(side="left")
        self._q(lh, "results").pack(side="left", padx=(5, 0))
        self.log = scrolledtext.ScrolledText(
            logf, height=14, font=("Consolas", 9) if sys.platform == "win32" else ("Monospace", 9)
        )
        self.log.pack(fill="both", expand=True)
        self.log.configure(state="disabled")

    def _switch_language(self) -> None:
        new = next((k for k, v in LANG_NAMES.items() if v == self.lang_choice.get()), self.lang)
        if new == self.lang:
            return
        if self.worker is not None and self.worker.is_alive():
            self.lang_choice.set(LANG_NAMES[self.lang])
            return
        old_log = self.log.get("1.0", "end")
        self.lang = new
        self.t = T[new]
        save_setting("lang", new)
        self.main.destroy()
        self._build()
        self._log(old_log)

    def show_about(self) -> None:
        from cctv_probe.notices import notices

        win = tk.Toplevel(self.root)
        win.title(self.t["about"])
        win.geometry("820x560")
        txt = scrolledtext.ScrolledText(
            win, wrap="none", font=("Consolas", 9) if sys.platform == "win32" else ("Monospace", 9)
        )
        txt.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        txt.insert("1.0", notices(self.lang))
        txt.configure(state="disabled")
        bf = ttk.Frame(win)
        bf.pack(fill="x", padx=8, pady=(0, 8))
        lic = licence_file()
        if lic is not None:
            ttk.Button(bf, text=self.t["full_licences"], command=lambda: open_path(lic)).pack(side="left")
        ttk.Button(bf, text="GitHub", command=lambda: webbrowser.open("https://github.com/dagre76/cctv-probe")).pack(
            side="left", padx=6
        )
        ttk.Button(bf, text=self.t["close"], command=win.destroy).pack(side="right")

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
                    self._log(self.t["failed"].format(err=mask_secrets(str(payload))))
                    if "401" in str(payload) or "nauthorized" in str(payload):
                        self._log(self.t["auth_hint"])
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
        self.lang_cb.configure(state="disabled" if on else "readonly")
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
        n = max(1, min(64, int(self.max_clients.get() or 8)))
        first = max(1, min(n, int(self.start_clients.get() or 1)))
        step = max(5, int(self.step.get() or 15))
        transport = self.transport.get()
        log.info(
            "GUI bench: brand=%s sub=%s channel=%s url=%s start_clients=%s max_clients=%s step=%s transport=%s",
            self.brand.get(),
            self.sub.get(),
            self.channel.get(),
            mask_url(target),
            first,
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

            self.q.put(("log", f"{mask_url(target)} · {first}→{n} client · {step} s"))
            report = run_bench(
                target,
                max_clients=n,
                start_clients=first,
                step_seconds=step,
                transport=transport,
                on_step=on_step,
                sleep=sleep,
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


def _settings_file() -> Path:
    return reports_dir() / "settings.json"


def load_setting(key: str):
    try:
        import json

        return json.loads(_settings_file().read_text(encoding="utf-8")).get(key)
    except (OSError, ValueError):
        return None


def save_setting(key: str, value) -> None:
    import json

    try:
        try:
            data = json.loads(_settings_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data[key] = value
        _settings_file().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def licence_file() -> Path | None:
    """THIRD-PARTY-LICENSES.txt next to the program or bundled inside it."""
    for base in (Path(sys.executable).parent, Path(getattr(sys, "_MEIPASS", "") or "."), Path.cwd()):
        p = base / "THIRD-PARTY-LICENSES.txt"
        if p.is_file():
            return p
    return None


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
