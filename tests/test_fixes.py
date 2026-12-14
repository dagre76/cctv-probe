"""Regression tests for the corrections made in 0.2.0."""

from cctv_probe.core.auditor import BitstreamAccumulator, _software_marker
from cctv_probe.core.nal import extract_nal_units
from cctv_probe.ingest.reader import apply_credentials, mask_url

IDR = b"\x00\x00\x00\x01\x65" + b"\xaa" * 3000
P = b"\x00\x00\x00\x01\x41" + b"\xbb" * 400


def _feed(acc, pts_dts, live=False):
    for i, (pts, dts) in enumerate(pts_dts):
        acc.feed_packet(IDR if i % 25 == 0 else P, ts_sec=i / 25.0, pts=pts, dts=dts)
    return acc.finalize()


def test_constant_pts_dts_offset_is_not_b_frames():
    # MP4 exports often carry pts = dts + constant offset with no reordering.
    acc = BitstreamAccumulator("h264")
    metrics, _, warnings = _feed(acc, [(i * 3600 + 7200, i * 3600) for i in range(50)])
    assert metrics.has_b_frames is False
    assert not any("B-frames" in w for w in warnings)


def test_reordered_pts_is_b_frames():
    order = []
    for g in range(0, 48, 3):  # decode order I/P, B, B -> pts out of order
        order += [g + 2, g, g + 1]
    acc = BitstreamAccumulator("h264")
    metrics, _, _ = _feed(acc, [(p * 3600, i * 3600) for i, p in enumerate(order)])
    assert metrics.has_b_frames is True
    assert metrics.b_frame_reorders > 0


def test_hevc_cra_is_not_counted_as_idr():
    cra = bytes([21 << 1, 1]) + b"\x00" * 10
    idr = bytes([19 << 1, 1]) + b"\x00" * 10
    assert extract_nal_units(b"\x00\x00\x01" + cra, "hevc")[0].is_idr is False
    assert extract_nal_units(b"\x00\x00\x01" + idr, "hevc")[0].is_idr is True


def test_micro_burst_only_for_live_streams():
    acc = BitstreamAccumulator("h264", is_live=False)
    metrics, _, warnings = _feed(acc, [(i * 3600, i * 3600) for i in range(50)])
    assert metrics.burst_measured is False and metrics.peak_to_average_ratio == 0
    assert not any("micro-burst" in w for w in warnings)
    acc = BitstreamAccumulator("h264", is_live=True)
    metrics, _, _ = _feed(acc, [(i * 3600, i * 3600) for i in range(50)])
    assert metrics.burst_measured is True and metrics.peak_to_average_ratio > 1


def test_credentials_from_environment(monkeypatch):
    monkeypatch.setenv("CCTV_USER", "admin")
    monkeypatch.setenv("CCTV_PASSWORD", "p@ss:w/rd")
    url = apply_credentials("rtsp://10.0.0.5:554/stream1")
    assert url == "rtsp://admin:p%40ss%3Aw%2Frd@10.0.0.5:554/stream1"
    assert mask_url(url) == "rtsp://***:***@10.0.0.5:554/stream1"
    # Explicit credentials in the URL win, files are untouched.
    assert apply_credentials("rtsp://u:p@cam/s") == "rtsp://u:p@cam/s"
    assert apply_credentials("clip.mp4") == "clip.mp4"


def test_no_environment_leaves_url_alone(monkeypatch):
    monkeypatch.delenv("CCTV_USER", raising=False)
    assert apply_credentials("rtsp://cam/s") == "rtsp://cam/s"


def test_container_encoder_tags():
    assert _software_marker("Lavf61.7.100") == "FFmpeg/libavformat (Lavf)"
    assert _software_marker("HandBrake 1.8.0") == "HandBrake transcoder"
    assert _software_marker("AXIS") is None


def test_audit_warns_on_short_gop_static_picture_and_sensor_cadence():
    from cctv_probe.core.auditor import BitstreamAccumulator

    acc = BitstreamAccumulator(codec="h264", is_live=True)
    k = n = 0
    t0 = 100.0
    while n < 150:
        if k % 6 != 5:  # 25 fps from a 30 Hz sensor
            media = k / 30
            key = n % 3 == 0
            nal = b"\x00\x00\x00\x01" + (b"\x65" if key else b"\x41") + (b"\x88" * (3600 if key else 30))
            acc.feed_packet(nal, t0 + media + 1.5, is_keyframe_hint=key, media_sec=media)
            n += 1
        k += 1
    _m, _s, warnings = acc.finalize()
    text = " ".join(warnings)
    assert "Very short GOP" in text and "almost empty" in text and "30 Hz" in text
