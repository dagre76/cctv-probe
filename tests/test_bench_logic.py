"""Bench metrics and degradation rules, without any network."""

from cctv_probe.bench.monitor import FrameEvent, window_stats
from cctv_probe.bench.report import render_html, verdict
from cctv_probe.bench.runner import BenchReport, BenchStep, Thresholds, evaluate


def _events(n, fps=25.0, skip_every=None, size=6000, gop=25):
    ev, k = [], 0
    for i in range(n):
        if skip_every and i % skip_every == 1 and i % gop:
            continue  # the camera did not produce this frame
        ev.append(FrameEvent(arrival=i / fps, pts_sec=i / fps, size=size, key=(i % gop == 0)))
        k += 1
    return ev


def test_window_counts_frames_and_skips():
    ws = window_stats(_events(250), 0.0, 10.0, 1 / 25, 640, 360)
    assert 24.5 <= ws.fps <= 25.1 and ws.skipped_frames == 0 and ws.gop_frames == 25
    assert ws.bits_per_pixel > 0 and not ws.stalled
    ws = window_stats(_events(250, skip_every=3), 0.0, 10.0, 1 / 25, 640, 360)
    assert ws.skipped_frames > 50 and ws.skipped_pct > 20


def test_stall_is_detected():
    ev = [e for e in _events(250) if not (3.0 <= e.arrival < 5.0)]
    ws = window_stats(ev, 0.0, 10.0, 1 / 25, 640, 360)
    assert ws.max_gap_ms >= 1900 and ws.stalled


def test_evaluate_thresholds():
    base = BenchStep(clients=0, sessions=1, fps=25, bitrate_mbps=4.0, bits_per_pixel=0.3, max_gap_ms=60, ttff_sec=0.6)
    same = BenchStep(
        clients=1, sessions=2, fps=24.8, bitrate_mbps=3.9, bits_per_pixel=0.29, max_gap_ms=70, ttff_sec=0.7
    )
    assert evaluate(same, base, Thresholds()) == []
    worse = BenchStep(
        clients=3,
        sessions=4,
        fps=17,
        skipped_pct=30,
        bitrate_mbps=1.2,
        bits_per_pixel=0.12,
        max_gap_ms=900,
        ttff_sec=2.5,
    )
    reasons = evaluate(worse, base, Thresholds())
    assert len(reasons) == 6


def test_verdict_and_html():
    rep = BenchReport(
        target="rtsp://***:***@cam/s",
        transport="tcp",
        codec="h264",
        width=1920,
        height=1080,
        step_seconds=15,
        max_clients=6,
    )
    rep.steps = [
        BenchStep(clients=0, sessions=1, fps=25, bitrate_mbps=4, bits_per_pixel=0.1, ttff_sec=0.6),
        BenchStep(clients=1, sessions=2, fps=25, bitrate_mbps=4, bits_per_pixel=0.1, ttff_sec=0.6),
        BenchStep(
            clients=2,
            sessions=3,
            fps=16,
            bitrate_mbps=2,
            bits_per_pixel=0.05,
            degraded=True,
            reasons=["fps -36%", "bitrate -50%"],
        ),
    ]
    rep.knee_clients, rep.max_ok_clients = 2, 1
    assert "1 added clients" in verdict(rep, "en") and "With 2" in verdict(rep, "en")
    assert "regge 1 client" in verdict(rep, "it")
    html = render_html(rep, "it")
    assert "<svg" in html and "Degrado" in html and "<script" not in html


def test_decimation_cadence_is_not_missing_frames():
    # 30 Hz sensor, 25 fps stream: drop 1 sensor frame in 6 (Axis in 60 Hz mode).
    ev, k, t = [], 0, 0.0
    while t < 10.0:
        if k % 6 != 5:
            ev.append(FrameEvent(arrival=t, pts_sec=t, size=1000, key=(len(ev) % 25 == 0)))
        k += 1
        t = k / 30
    base = window_stats(ev, 0.0, 10.0, None, 640, 360)
    assert 24.5 <= base.fps <= 25.5 and base.skipped_pct < 1
    step = window_stats(ev, 0.0, 10.0, 1 / base.fps, 640, 360)
    assert step.skipped_pct < 1
    assert base.sensor_hz == 30.0
    even = window_stats(_events(250), 0.0, 10.0, None, 640, 360)
    assert even.sensor_hz is None
