from pathlib import Path

from cctv_probe.core.auditor import BitstreamAccumulator
from cctv_probe.core.sei import AXIS_SIGNED_VIDEO_UUID
from cctv_probe.ingest.reader import mask_url
from cctv_probe.models import AuditReport, StreamInfo
from cctv_probe.reporting.exporter import export_html, export_json


def test_mask_url():
    assert mask_url("rtsp://admin:SuperSecret@192.168.1.50:554/stream1") == "rtsp://***:***@192.168.1.50:554/stream1"
    assert mask_url("./local_file.mp4") == "./local_file.mp4"


def test_auditor_gop_par_and_sei(tmp_path: Path):
    acc = BitstreamAccumulator(codec="h264", burst_window_ms=50, is_live=True)
    sei_body = AXIS_SIGNED_VIDEO_UUID + b"TEST_SIG"
    sei_nal = b"\x00\x00\x00\x01\x06" + bytes([5, len(sei_body)]) + sei_body + b"\x80"
    idr_pkt = sei_nal + b"\x00\x00\x00\x01\x65" + (b"\xaa" * 50_000)
    p_pkt = b"\x00\x00\x00\x01\x41" + (b"\xbb" * 4_000)

    # 2 GOPs of 25 frames each at 25 fps (2.0s)
    for idx in range(50):
        ts = idx / 25.0
        pkt = idr_pkt if idx % 25 == 0 else p_pkt
        acc.feed_packet(pkt, ts_sec=ts, pts=idx * 3600, dts=idx * 3600)

    metrics, sei_summary, warnings = acc.finalize()
    assert metrics.frames_total == 50
    assert metrics.i_frames_total == 2
    assert metrics.gop_frames_avg == 25.0
    assert metrics.has_b_frames is False
    assert metrics.peak_to_average_ratio > 2.0
    assert sei_summary.signed_video_detected is True
    assert sei_summary.signed_video_gop_coverage == 1.0

    # Verify JSON & HTML exporters
    report = AuditReport(
        target="rtsp://***:***@192.168.1.50/stream1",
        source_type="rtsp",
        stream_info=StreamInfo(codec="h264", width=1920, height=1080, transport="tcp"),
        bitstream=metrics,
        sei=sei_summary,
        warnings=warnings,
    )
    json_p = tmp_path / "out.json"
    html_p = tmp_path / "out.html"
    export_json(report, json_p)
    export_html(report, html_p)
    assert json_p.exists() and "Axis Signed Video" in json_p.read_text(encoding="utf-8")
    assert html_p.exists() and "<svg" in html_p.read_text(encoding="utf-8")
