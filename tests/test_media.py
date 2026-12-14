"""End-to-end: real H.264 files and a local RTSP test camera (no hardware needed)."""

import time
from fractions import Fraction

import pytest

av = pytest.importorskip("av")

from cctv_probe.bench.runner import run_bench  # noqa: E402
from cctv_probe.core.auditor import run_audit  # noqa: E402
from cctv_probe.fakecam.server import FakeCamera  # noqa: E402


def _write_clip(path, bframes, gop=25, frames=100):
    out = av.open(str(path), "w")
    st = out.add_stream("libx264", rate=25)
    st.codec_context.width, st.codec_context.height = 320, 180
    st.codec_context.pix_fmt = "yuv420p"
    st.codec_context.options = {
        "bf": str(bframes),
        "g": str(gop),
        "keyint_min": str(gop),
        "sc_threshold": "0",
        "preset": "ultrafast",
    }
    for i in range(frames):
        fr = av.VideoFrame(320, 180, "yuv420p")
        for plane in fr.planes:
            plane.update(bytes([(i * 3) % 255]) * (plane.line_size * plane.height))
        fr.pts, fr.time_base = i, Fraction(1, 25)
        for pkt in st.encode(fr):
            out.mux(pkt)
    for pkt in st.encode():
        out.mux(pkt)
    out.close()


def test_file_without_b_frames(tmp_path):
    clip = tmp_path / "nob.mp4"
    _write_clip(clip, bframes=0)
    rep = run_audit(str(clip))
    assert rep.bitstream.has_b_frames is False
    assert rep.bitstream.gop_frames_avg == 25
    assert rep.bitstream.burst_measured is False
    assert rep.bitstream.container_encoder and "Lavf" in rep.bitstream.container_encoder
    assert any("Lavf" in s for s in rep.sei.reencoding_signatures)


def test_file_with_b_frames(tmp_path):
    clip = tmp_path / "withb.mp4"
    _write_clip(clip, bframes=2, gop=50)
    rep = run_audit(str(clip))
    assert rep.bitstream.has_b_frames is True
    assert rep.bitstream.gop_frames_avg == 50


@pytest.fixture(scope="module")
def camera():
    cam = FakeCamera(port=0, max_sessions=5, degrade_after=2, width=320, height=180, fps=25).start()
    yield cam
    cam.stop()


def test_rtsp_audit(camera):
    rep = run_audit(camera.url, duration=3)
    assert rep.source_type == "rtsp" and rep.stream_info.codec == "h264"
    assert 20 <= rep.bitstream.fps_avg <= 30
    assert rep.bitstream.burst_measured is True


def test_bench_finds_the_knee_and_cleans_up(camera):
    rep = run_bench(camera.url, max_clients=4, step_seconds=3, settle_seconds=1, timeout_sec=5)
    assert not rep.aborted
    # Witness + 2 clients = 3 playing > degrade_after (2): the knee is at 2 added clients.
    assert rep.knee_clients == 2 and rep.max_ok_clients == 1
    assert rep.steps[0].ttff_sec is not None and rep.steps[0].ttff_sec < 2.5
    # The camera notices closed connections asynchronously: give it a moment.
    deadline = time.monotonic() + 5
    while camera.playing_count() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert camera.playing_count() == 0


def test_bench_fast_ramp_skips_early_steps(camera):
    deadline = time.monotonic() + 5
    while camera.playing_count() and time.monotonic() < deadline:
        time.sleep(0.1)
    rep = run_bench(camera.url, max_clients=4, start_clients=2, step_seconds=3, settle_seconds=1, timeout_sec=5)
    assert not rep.aborted and rep.start_clients == 2
    assert [s.clients for s in rep.steps][:2] == [0, 2]
    assert rep.knee_clients == 2


def test_session_limit_found_by_the_probe_is_not_a_degradation():
    cam = FakeCamera(port=0, max_sessions=4, degrade_after=10, width=320, height=180, fps=25).start()
    try:
        url = cam.url.replace("rtsp://", "rtsp://admin:secret@")
        # autostop off: on a slow CI runner a short step can look degraded; what matters here is
        # that the refused extra session is recorded as the session limit, not as "no image".
        rep = run_bench(url, max_clients=6, step_seconds=3, settle_seconds=1, timeout_sec=5, autostop=False)
        assert rep.session_limit == 4
        assert all("no image for a new viewer" not in s.reasons for s in rep.steps)
        assert "secret" not in rep.model_dump_json()
    finally:
        cam.stop()
