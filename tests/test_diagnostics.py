"""The technical log: written, and never with passwords."""

import logging

from cctv_probe import diagnostics
from cctv_probe.diagnostics import MaskingFormatter, mask_secrets


def test_mask_secrets():
    assert mask_secrets("open rtsp://admin:S3cr3t@10.0.0.5/s") == "open rtsp://***:***@10.0.0.5/s"
    assert mask_secrets("RTSPS://u:p@cam:322/x and rtsp://cam/y") == "RTSPS://***:***@cam:322/x and rtsp://cam/y"


def test_formatter_masks_message_and_traceback():
    fmt = MaskingFormatter("%(message)s")
    try:
        raise RuntimeError("cannot open rtsp://admin:pw@cam/s")
    except RuntimeError:
        import sys

        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed rtsp://a:b@h/p", None, sys.exc_info())
    out = fmt.format(rec)
    assert "pw@" not in out and "a:b@" not in out and "***:***@cam" in out


def test_setup_logging_writes_file(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "_configured", None)
    path = diagnostics.setup_logging(tmp_path)
    logging.getLogger("cctv_probe.test").info("hello rtsp://u:secret@cam/s")
    for h in logging.getLogger("cctv_probe").handlers:
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "cctv-probe" in text and "hello rtsp://***:***@cam/s" in text and "secret" not in text
    for h in list(logging.getLogger("cctv_probe").handlers):
        logging.getLogger("cctv_probe").removeHandler(h)
        h.close()
    monkeypatch.setattr(diagnostics, "_configured", None)


def test_reports_never_contain_passwords(tmp_path):
    from cctv_probe.bench.report import export_bench
    from cctv_probe.bench.runner import BenchReport, BenchStep

    rep = BenchReport(target="rtsp://***:***@10.0.0.1/s", transport="tcp", step_seconds=5, max_clients=2)
    rep.steps.append(BenchStep(clients=0, sessions=1, errors=["probe: 'rtsp://root:matrix@10.0.0.1/s'"]))
    export_bench(rep, tmp_path / "b.html", tmp_path / "b.json", "it")
    for f in ("b.html", "b.json"):
        assert "matrix" not in (tmp_path / f).read_text(encoding="utf-8")
