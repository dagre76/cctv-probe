"""Stream sessions used by the bench: the witness and the load clients.

Everything here is demux-only (PyAV, no decoding), so the PC running the bench
is not the bottleneck even with many sessions.
"""

from __future__ import annotations

import logging
import statistics
import threading
import time
from dataclasses import dataclass, field

from cctv_probe.ingest.reader import open_media

log = logging.getLogger("cctv_probe.bench")


@dataclass
class FrameEvent:
    arrival: float  # time.monotonic() when the packet was demuxed
    pts_sec: float  # presentation time in seconds (camera clock)
    size: int  # bytes
    key: bool


@dataclass
class WindowStats:
    """What the witness saw in one measurement window."""

    duration_sec: float = 0.0
    frames: int = 0
    fps: float = 0.0
    skipped_frames: int = 0
    skipped_pct: float = 0.0
    bitrate_mbps: float = 0.0
    bits_per_pixel: float = 0.0
    gop_frames: float = 0.0
    max_gap_ms: float = 0.0
    jitter_ms: float = 0.0
    stalled: bool = False
    sensor_hz: float | None = None  # set when frames are taken from a faster sensor on a regular cadence


def _cadence_interval(deltas: list[float]) -> float | None:
    """Nominal frame interval when no reference is given (the baseline).

    Normally the median spacing. If no spacing exceeds 2.5x the median, the
    stream only ever skips single sensor frames on a regular cadence (for
    example 25 fps taken from a 30 Hz sensor): the mean spacing is then the
    real frame rate, and using the median would report phantom losses.
    """
    if not deltas:
        return None
    med = statistics.median(deltas)
    if med > 0 and max(deltas) <= 2.5 * med:
        return statistics.mean(deltas)
    return med


def _sensor_rate(deltas: list[float]) -> float | None:
    """Sensor rate when the stream drops single sensor frames on a regular cadence.

    Example: 25 fps from a 30 Hz sensor gives spacings of 33 ms and 67 ms
    (one long gap every 5 frames). Motion is then slightly uneven; on 50 Hz
    mains the capture mode should be 50/25 Hz. Returns None for an even stream.
    """
    if len(deltas) < 20:
        return None
    short = statistics.median(deltas)
    if short <= 0:
        return None
    longs = [d for d in deltas if 1.6 * short < d < 2.4 * short]
    others = [d for d in deltas if d >= 2.4 * short]
    frac = len(longs) / len(deltas)
    if others or not 0.05 <= frac <= 0.5:
        return None
    hz = 1.0 / short
    for nominal in (30.0, 60.0, 25.0, 50.0):
        if abs(hz - nominal) / nominal < 0.04:
            return nominal
    return round(hz, 1)


def window_stats(
    events: list[FrameEvent], t0: float, t1: float, frame_interval: float | None, width: int, height: int
) -> WindowStats:
    """Compute witness metrics for events that arrived in [t0, t1).

    ``frame_interval`` is the nominal time between frames (from the baseline).
    A presentation-time jump of two or more intervals means frames are missing.
    Over RTSP/TCP (the default) nothing is lost on the network, so missing
    frames are frames the camera did not produce: an overloaded encoder skips
    them. Over UDP they can also be network losses.
    """
    ev = [e for e in events if t0 <= e.arrival < t1]
    dur = max(1e-6, t1 - t0)
    st = WindowStats(duration_sec=round(dur, 2))
    if len(ev) < 2:
        st.stalled = True
        st.max_gap_ms = round(dur * 1000, 1)
        return st

    st.frames = len(ev)
    st.fps = round(len(ev) / dur, 2)
    total_bytes = sum(e.size for e in ev)
    st.bitrate_mbps = round(total_bytes * 8 / dur / 1e6, 3)
    if width and height:
        st.bits_per_pixel = round(total_bytes * 8 / (len(ev) * width * height), 4)

    pts = sorted(e.pts_sec for e in ev)
    deltas = [b - a for a, b in zip(pts, pts[1:], strict=False) if b > a]
    interval = frame_interval or _cadence_interval(deltas)
    if interval and interval > 0 and len(pts) >= 2:
        # Frames the camera should have produced over the covered camera time,
        # minus those received. Counting over the whole span (instead of gap by
        # gap) keeps a regular decimation cadence from looking like losses: a
        # sensor running at 30 Hz that streams 25 fps has timestamps spaced
        # 33,33,33,33,67 ms, which is 25 fps with nothing missing.
        expected = round((pts[-1] - pts[0]) / interval) + 1
        skipped = max(0, expected - len(pts))
        st.skipped_frames = int(skipped)
        st.skipped_pct = round(100.0 * skipped / expected, 2) if expected else 0.0

    st.sensor_hz = _sensor_rate(deltas)

    arr = [e.arrival for e in ev]
    gaps = [b - a for a, b in zip(arr, arr[1:], strict=False)]
    edge = max(ev[0].arrival - t0, t1 - ev[-1].arrival)
    st.max_gap_ms = round(max(gaps + [edge]) * 1000, 1)
    # Arrival jitter: spread of (arrival spacing - camera spacing), in ms.
    by_arrival = sorted(ev, key=lambda e: e.arrival)
    diffs = [
        (b.arrival - a.arrival) - (b.pts_sec - a.pts_sec)
        for a, b in zip(by_arrival, by_arrival[1:], strict=False)
        if b.pts_sec > a.pts_sec
    ]
    if len(diffs) >= 2:
        st.jitter_ms = round(statistics.pstdev(diffs) * 1000, 2)

    keys = [i for i, e in enumerate(sorted(ev, key=lambda e: e.pts_sec)) if e.key]
    if len(keys) >= 2:
        st.gop_frames = round(statistics.mean(b - a for a, b in zip(keys, keys[1:], strict=False)), 1)
    if st.max_gap_ms > 1000:
        st.stalled = True
    return st


class _Session(threading.Thread):
    """Base: open the stream, demux until stopped, never decode."""

    def __init__(self, url: str, transport: str, timeout_sec: float, name: str):
        super().__init__(daemon=True, name=name)
        self.url, self.transport, self.timeout_sec = url, transport, timeout_sec
        self.stop_event = threading.Event()
        self.ready = threading.Event()  # first frame received (or failed)
        self.error: str | None = None
        self.connect_sec: float | None = None
        self.first_key_sec: float | None = None
        self.width = self.height = 0
        self.codec = ""
        self.frames = 0
        self.bytes = 0

    def on_packet(self, arrival: float, pts_sec: float, size: int, key: bool) -> None:  # pragma: no cover
        pass

    def run(self) -> None:
        t_start = time.monotonic()
        container = None
        try:
            container, vs, _ = open_media(
                self.url, transport=self.transport, timeout_sec=self.timeout_sec, fast_start=True
            )
            self.connect_sec = time.monotonic() - t_start
            ctx = vs.codec_context
            self.width, self.height = ctx.width or 0, ctx.height or 0
            self.codec = (ctx.name or "").lower()
            tb = float(vs.time_base) if vs.time_base else 1 / 90000
            for pkt in container.demux(vs):
                if self.stop_event.is_set():
                    break
                if not pkt.size:
                    continue
                now = time.monotonic()
                ref = pkt.pts if pkt.pts is not None else pkt.dts
                key = bool(pkt.is_keyframe)
                if self.first_key_sec is None and key:
                    self.first_key_sec = now - t_start
                    self.ready.set()
                self.frames += 1
                self.bytes += pkt.size
                if ref is not None:
                    self.on_packet(now, ref * tb, pkt.size, key)
        except Exception as exc:  # network errors, refused sessions, timeouts
            if not self.stop_event.is_set():
                self.error = _short_error(exc)
                log.warning(
                    "session %s error after %.2fs, %d frames: %s: %s",
                    self.name,
                    time.monotonic() - t_start,
                    self.frames,
                    type(exc).__name__,
                    exc,
                )
        finally:
            log.debug(
                "session %s closed: %d frames, %d bytes, connect=%s first_key=%s",
                self.name,
                self.frames,
                self.bytes,
                _fmt(self.connect_sec),
                _fmt(self.first_key_sec),
            )
            self.ready.set()
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass

    def stop(self) -> None:
        self.stop_event.set()


class Witness(_Session):
    """The session that plays the part of the recorder and is measured."""

    def __init__(self, url: str, transport: str = "tcp", timeout_sec: float = 10.0):
        super().__init__(url, transport, timeout_sec, name="witness")
        self._lock = threading.Lock()
        self.events: list[FrameEvent] = []

    def on_packet(self, arrival: float, pts_sec: float, size: int, key: bool) -> None:
        with self._lock:
            self.events.append(FrameEvent(arrival, pts_sec, size, key))

    def window(self, t0: float, t1: float, frame_interval: float | None = None) -> WindowStats:
        with self._lock:
            ev = list(self.events)
        return window_stats(ev, t0, t1, frame_interval, self.width, self.height)


class LoadClient(_Session):
    """An extra viewer. It only consumes the stream."""

    def __init__(self, url: str, index: int, transport: str = "tcp", timeout_sec: float = 10.0):
        super().__init__(url, transport, timeout_sec, name=f"load-{index}")
        self.index = index
        self.started_at = time.monotonic()

    def mark(self) -> None:
        """Remember the frame count at the start of a measurement window."""
        self._mark_frames = self.frames
        self._mark_time = time.monotonic()

    def fps_since_mark(self) -> float:
        t0 = getattr(self, "_mark_time", self.started_at)
        f0 = getattr(self, "_mark_frames", 0)
        dt = time.monotonic() - t0
        return (self.frames - f0) / dt if dt > 0 else 0.0


def measure_ttff(url: str, transport: str = "tcp", timeout_sec: float = 10.0) -> tuple[float | None, str | None]:
    """Time to first frame: open a short extra session and wait for the first keyframe.

    This is what an operator waits for when switching to the camera in a VMS.
    """
    probe = _Session(url, transport, timeout_sec, name="ttff")
    probe.start()
    probe.ready.wait(timeout_sec + 2)
    probe.stop()
    probe.join(timeout=3)
    if probe.first_key_sec is not None:
        return round(probe.first_key_sec, 3), None
    return None, probe.error or "no keyframe within timeout"


def _fmt(v: float | None) -> str:
    return "-" if v is None else f"{v:.2f}s"


def _short_error(exc: Exception) -> str:
    from cctv_probe.diagnostics import mask_secrets

    text = mask_secrets(str(exc) or type(exc).__name__)
    low = text.lower()
    if "4xx" in low or "453" in low or "bandwidth" in low:
        return "session refused by the camera (RTSP 4xx)"
    if "5xx" in low or "503" in low or "server error" in low:
        return "session refused by the camera (RTSP 5xx)"
    if "401" in low or "unauthorized" in low:
        return "authentication failed (RTSP 401): wrong user or password, or wrong stream path for this brand"
    if "timed out" in low or "timeout" in low:
        return "timeout"
    if "refused" in low:
        return "connection refused"
    return text[:120]


@dataclass
class StepRecord:
    """Raw per-step data before evaluation (kept simple for tests)."""

    clients: int
    witness: WindowStats
    ttff_sec: float | None
    load_fps: list[float] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
