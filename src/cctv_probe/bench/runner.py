"""cctv-probe bench: how a camera degrades as viewers are added.

One *witness* session plays the part of the recorder and is measured for the
whole test. Extra *load* sessions are added one at a time. At every step the
witness is compared with the baseline (no extra load). The test stops by
itself at the first sign of degradation, so the camera is pushed to its limit
only for a few seconds.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from cctv_probe.bench.monitor import LoadClient, WindowStats, Witness, measure_ttff
from cctv_probe.ingest.reader import mask_url

HARD_MAX_CLIENTS = 64
log = logging.getLogger("cctv_probe.bench")


class Thresholds(BaseModel):
    fps_drop_pct: float = 10.0  # witness frame rate below baseline by more than this
    skipped_pct: float = 1.0  # missing frames above baseline by more than this (points)
    bitrate_drop_pct: float = 15.0  # silent bitrate throttling
    bpp_drop_pct: float = 15.0  # bits per pixel: compression tightened
    max_gap_ms: float = 500.0  # longest pause between two frames (absolute floor)
    ttff_factor: float = 2.0  # time to first frame grows by this factor...
    ttff_extra_sec: float = 1.0  # ...and by at least this many seconds


class BenchStep(BaseModel):
    clients: int  # extra viewers added by the bench
    sessions: int  # sessions opened by the bench (witness + clients)
    fps: float = 0.0
    skipped_pct: float = 0.0
    bitrate_mbps: float = 0.0
    bits_per_pixel: float = 0.0
    gop_frames: float = 0.0
    max_gap_ms: float = 0.0
    jitter_ms: float = 0.0
    ttff_sec: float | None = None
    load_min_fps: float | None = None
    degraded: bool = False
    reasons: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    sensor_hz: float | None = None


class BenchReport(BaseModel):
    tool: str = "cctv-probe bench"
    tool_version: str = Field(default_factory=lambda: __import__("cctv_probe").__version__)
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    target: str
    transport: str
    codec: str = ""
    width: int = 0
    height: int = 0
    step_seconds: float = 0.0
    max_clients: int = 0
    start_clients: int = 1
    thresholds: Thresholds = Field(default_factory=Thresholds)
    steps: list[BenchStep] = Field(default_factory=list)
    knee_clients: int | None = None  # first step where the witness degraded
    max_ok_clients: int = 0  # last step with no degradation
    session_limit: int | None = None  # sessions accepted before the camera refused one
    stopped_reason: str = ""
    aborted: bool = False


def evaluate(step: BenchStep, base: BenchStep, th: Thresholds) -> list[str]:
    """Return the reasons why ``step`` counts as degraded against ``base``."""
    reasons: list[str] = []

    def drop(cur: float, ref: float) -> float:
        return 100.0 * (ref - cur) / ref if ref > 0 else 0.0

    if base.fps > 0 and drop(step.fps, base.fps) > th.fps_drop_pct:
        reasons.append(f"fps -{drop(step.fps, base.fps):.0f}%")
    if step.skipped_pct - base.skipped_pct > th.skipped_pct:
        reasons.append(f"missing frames {step.skipped_pct:.1f}%")
    if base.bitrate_mbps > 0 and drop(step.bitrate_mbps, base.bitrate_mbps) > th.bitrate_drop_pct:
        reasons.append(f"bitrate -{drop(step.bitrate_mbps, base.bitrate_mbps):.0f}%")
    if base.bits_per_pixel > 0 and drop(step.bits_per_pixel, base.bits_per_pixel) > th.bpp_drop_pct:
        reasons.append(f"quality (bits/pixel) -{drop(step.bits_per_pixel, base.bits_per_pixel):.0f}%")
    gap_limit = max(th.max_gap_ms, 3 * base.max_gap_ms)
    if step.max_gap_ms > gap_limit:
        reasons.append(f"pause {step.max_gap_ms:.0f} ms")
    if step.ttff_sec is not None and base.ttff_sec is not None:
        if step.ttff_sec > max(base.ttff_sec * th.ttff_factor, base.ttff_sec + th.ttff_extra_sec):
            reasons.append(f"time to image {base.ttff_sec:.1f} -> {step.ttff_sec:.1f} s")
    return reasons


def _to_step(clients: int, ws: WindowStats) -> BenchStep:
    return BenchStep(
        clients=clients,
        sessions=clients + 1,
        fps=ws.fps,
        skipped_pct=ws.skipped_pct,
        bitrate_mbps=ws.bitrate_mbps,
        bits_per_pixel=ws.bits_per_pixel,
        gop_frames=ws.gop_frames,
        max_gap_ms=ws.max_gap_ms,
        jitter_ms=ws.jitter_ms,
        sensor_hz=ws.sensor_hz,
    )


def _step_line(s: BenchStep) -> str:
    return (
        f"fps={s.fps} missing={s.skipped_pct}% bitrate={s.bitrate_mbps}Mbps bpp={s.bits_per_pixel} gop={s.gop_frames} "
        f"max_gap={s.max_gap_ms}ms jitter={s.jitter_ms}ms ttff={s.ttff_sec} load_min_fps={s.load_min_fps} "
        f"degraded={s.degraded} {'; '.join(s.reasons)}"
    )


def run_bench(
    url: str,
    max_clients: int = 8,
    step_seconds: float = 15.0,
    start_clients: int = 1,
    settle_seconds: float = 3.0,
    transport: str = "tcp",
    timeout_sec: float = 10.0,
    autostop: bool = True,
    measure_time_to_image: bool = True,
    thresholds: Thresholds | None = None,
    on_step: Callable[[BenchStep], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> BenchReport:
    """Run the ramp. All sessions opened here are closed before returning."""
    th = thresholds or Thresholds()
    max_clients = max(1, min(max_clients, HARD_MAX_CLIENTS))
    start_clients = max(1, min(start_clients, max_clients))
    report = BenchReport(
        target=mask_url(url),
        transport=transport,
        step_seconds=step_seconds,
        max_clients=max_clients,
        start_clients=start_clients,
        thresholds=th,
    )

    witness = Witness(url, transport=transport, timeout_sec=timeout_sec)
    clients: list[LoadClient] = []
    log.info(
        "bench start: %s transport=%s start_clients=%d max_clients=%d step=%ss settle=%ss autostop=%s",
        mask_url(url),
        transport,
        start_clients,
        max_clients,
        step_seconds,
        settle_seconds,
        autostop,
    )
    witness.start()
    try:
        witness.ready.wait(timeout_sec + 2)
        if witness.error or witness.first_key_sec is None:
            log.error("witness could not start: %s", witness.error or "no keyframe within timeout")
            report.stopped_reason = f"witness could not start: {witness.error or 'no keyframe'}"
            report.aborted = True
            return report
        report.codec, report.width, report.height = witness.codec, witness.width, witness.height

        # Baseline: witness alone.
        sleep(settle_seconds)
        t0 = time.monotonic()
        sleep(step_seconds)
        ws = witness.window(t0, time.monotonic())
        base = _to_step(0, ws)
        frame_interval = 1.0 / base.fps if base.fps > 0 else None
        if measure_time_to_image:
            base.ttff_sec, err = measure_ttff(url, transport, timeout_sec)
            if err:
                base.errors.append(f"time-to-image probe: {err}")
        report.steps.append(base)
        log.info("baseline: %s", _step_line(base))
        if on_step:
            on_step(base)
        if ws.stalled or base.fps <= 0:
            report.stopped_reason = "the stream stalls even without extra load"
            report.aborted = True
            return report

        for k in range(1, max_clients + 1):
            client = LoadClient(url, k, transport=transport, timeout_sec=timeout_sec)
            client.start()
            clients.append(client)
            client.ready.wait(timeout_sec + 2)
            if client.error or client.first_key_sec is None:
                report.session_limit = k  # witness + (k-1) clients were accepted
                step = BenchStep(clients=k, sessions=k + 1, errors=[f"client {k}: {client.error or 'no image'}"])
                step.degraded = True
                step.reasons.append("session refused")
                report.steps.append(step)
                if on_step:
                    on_step(step)
                report.stopped_reason = f"the camera refused session {k + 1} (counting the measuring client)"
                log.warning("client %d refused: %s", k, client.error or "no image")
                break

            if k < start_clients:
                continue  # open the first clients together; measuring starts at start_clients

            sleep(settle_seconds)
            t0 = time.monotonic()
            for c in clients:
                c.mark()
            sleep(step_seconds)
            ws = witness.window(t0, time.monotonic(), frame_interval)
            step = _to_step(k, ws)
            alive = [c for c in clients if c.error is None]
            if alive:
                step.load_min_fps = round(min(c.fps_since_mark() for c in alive), 2)
            step.errors += [f"client {c.index}: {c.error}" for c in clients if c.error]
            probe_refused = False
            if measure_time_to_image:
                step.ttff_sec, err = measure_ttff(url, transport, timeout_sec)
                if err:
                    step.errors.append(f"time-to-image probe: {err}")
                    step.ttff_sec = None
                    if err.startswith("session refused"):
                        # The stream is fine but the camera accepts no more sessions: a limit, not a degradation.
                        probe_refused = True
                        report.session_limit = step.sessions
                    else:
                        step.reasons.append("no image for a new viewer")
            if witness.error:
                step.reasons.append(f"witness lost: {witness.error}")
            if ws.stalled:
                step.reasons.append("witness stalled")
            step.reasons += evaluate(step, base, th)
            step.degraded = bool(step.reasons)
            report.steps.append(step)
            log.info(
                "step %d: %s%s", k, _step_line(step), "" if not step.errors else " | errors: " + "; ".join(step.errors)
            )
            if on_step:
                on_step(step)
            if step.degraded and report.knee_clients is None:
                report.knee_clients = k
                if autostop:
                    report.stopped_reason = "stopped at the first degradation (autostop)"
                    break
            if witness.error:
                report.stopped_reason = "witness session lost"
                break
            if probe_refused and not step.degraded:
                report.stopped_reason = (
                    f"the camera refused session {step.sessions + 1} (counting the measuring client)"
                )
                log.warning("camera refused session %d: session limit", step.sessions + 1)
                break
        else:
            report.stopped_reason = "maximum number of clients reached"

        ok_steps = [s.clients for s in report.steps if not s.degraded]
        report.max_ok_clients = max(ok_steps) if ok_steps else 0
        log.info(
            "bench end: %s | max_ok=%s knee=%s session_limit=%s",
            report.stopped_reason,
            report.max_ok_clients,
            report.knee_clients,
            report.session_limit,
        )
        return report
    except KeyboardInterrupt:
        report.aborted = True
        report.stopped_reason = "interrupted by the user"
        log.info("bench interrupted by the user")
        return report
    except Exception:
        log.exception("bench failed")
        raise
    finally:
        for c in clients:
            c.stop()
        witness.stop()
        for c in clients:
            c.join(timeout=3)
        witness.join(timeout=3)
