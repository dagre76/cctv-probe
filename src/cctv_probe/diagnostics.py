"""Technical log for field tests: what happened, and why a test failed.

The log goes to ``cctv-probe.log`` in the reports folder (Documents/cctv-probe),
rotates at 2 MB and never contains camera passwords: every RTSP address is
masked as ``rtsp://***:***@host`` before it is written.
"""

from __future__ import annotations

import logging
import logging.handlers
import platform
import re
import sys
from pathlib import Path

LOG_NAME = "cctv-probe.log"
_URL_CREDS = re.compile(r"(rtsps?://)[^/@\s\"']+@", re.IGNORECASE)
_configured: Path | None = None

log = logging.getLogger("cctv_probe")


def reports_dir() -> Path:
    """Documents/cctv-probe (or ~/cctv-probe when there is no Documents folder)."""
    docs = Path.home() / "Documents"
    base = docs if docs.is_dir() else Path.home()
    out = base / "cctv-probe"
    out.mkdir(parents=True, exist_ok=True)
    return out


def mask_secrets(text: str) -> str:
    return _URL_CREDS.sub(r"\1***:***@", text)


class MaskingFormatter(logging.Formatter):
    """Formats the record (traceback included), then removes credentials from the text."""

    def format(self, record: logging.LogRecord) -> str:
        return mask_secrets(super().format(record))


def setup_logging(directory: Path | None = None, level: int = logging.DEBUG) -> Path:
    """Attach the rotating log file once per process and write a header. Returns the log path."""
    global _configured
    if _configured is not None:
        return _configured
    directory = directory or reports_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / LOG_NAME
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(
        MaskingFormatter("%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    log.addHandler(handler)
    log.setLevel(level)
    log.propagate = False
    _configured = path
    log.info("=" * 70)
    log.info("cctv-probe %s started (%s)", _version(), " ".join(sys.argv[1:]) or "no arguments")
    log.info(
        "system: %s %s | Python %s | frozen=%s",
        platform.system(),
        platform.release(),
        platform.python_version(),
        getattr(sys, "frozen", False),
    )
    log.info("libraries: %s", _libs())
    return path


def log_path() -> Path | None:
    return _configured


def _version() -> str:
    from cctv_probe import __version__

    return __version__


def _libs() -> str:
    parts = []
    try:
        import av

        parts.append(f"PyAV {av.__version__}")
        try:
            libav = getattr(av, "library_versions", {}) or {}
            if "libavformat" in libav:
                parts.append("libavformat " + ".".join(str(x) for x in libav["libavformat"]))
        except Exception:
            pass
    except Exception as exc:  # PyAV missing or broken: worth knowing
        parts.append(f"PyAV not available ({exc})")
    return ", ".join(parts)
