from __future__ import annotations

import logging
import os
import time
from urllib.parse import quote, urlsplit, urlunsplit

ENV_USER = "CCTV_USER"
ENV_PASSWORD = "CCTV_PASSWORD"


def is_rtsp(source: str) -> bool:
    lower = source.strip().lower()
    return lower.startswith("rtsp://") or lower.startswith("rtsps://")


def mask_url(source: str) -> str:
    """Mask user:password in RTSP/HTTP URLs so credentials never leak into logs or reports."""
    if "://" not in source:
        return source
    try:
        parts = urlsplit(source)
        if parts.username is None and parts.password is None:
            return source
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
        netloc = f"***:***@{host}{port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except Exception:
        return source


def apply_credentials(source: str, user: str | None = None, password: str | None = None) -> str:
    """Insert credentials into an RTSP URL that has none.

    Credentials come from the arguments or from the CCTV_USER / CCTV_PASSWORD
    environment variables, so they never need to be typed on the command line
    (where they would end up in the shell history and the process list).
    A URL that already contains credentials is returned unchanged.
    """
    if not is_rtsp(source):
        return source
    parts = urlsplit(source)
    if parts.username is not None:
        return source
    user = user if user is not None else os.environ.get(ENV_USER)
    password = password if password is not None else os.environ.get(ENV_PASSWORD)
    if not user:
        return source
    userinfo = quote(user, safe="")
    if password:
        userinfo += ":" + quote(password, safe="")
    return urlunsplit((parts.scheme, f"{userinfo}@{parts.netloc}", parts.path, parts.query, parts.fragment))


def detect_length_size(extradata: bytes | None, codec_name: str) -> int | None:
    """
    Detect whether container packets use length-prefixed NAL framing (AVCC/HVCC)
    and return the length field size in bytes (typically 4).
    Returns None if Annex-B start codes are expected.
    """
    if not extradata or len(extradata) < 5:
        return None
    # Annex-B extradata starts with 0x000001 or 0x00000001
    if extradata.startswith(b"\x00\x00\x01") or extradata.startswith(b"\x00\x00\x00\x01"):
        return None

    codec = codec_name.lower()
    if codec in ("h264", "avc", "avc1"):
        # AVCDecoderConfigurationRecord: version == 1, lengthSizeMinusOne in byte 4 & 0x03
        if extradata[0] == 1:
            return (extradata[4] & 0x03) + 1
    elif codec in ("hevc", "h265", "hvc1", "hev1"):
        # HEVCDecoderConfigurationRecord: version == 1, lengthSizeMinusOne in byte 21 & 0x03
        if extradata[0] == 1 and len(extradata) >= 22:
            return (extradata[21] & 0x03) + 1
    return None


def open_media(
    source: str,
    transport: str = "tcp",
    timeout_sec: float = 10.0,
    fast_start: bool = False,
) -> tuple[object, object, int | None]:
    """
    Open an RTSP stream or local media file with PyAV in demux-only mode.
    Returns (container, video_stream, length_size).

    ``fast_start`` limits FFmpeg's initial stream analysis, so the time to the
    first frame is close to what a VMS client sees (camera + network), not
    FFmpeg's probing time. The probed packets are kept, not discarded.
    """
    import av  # Lazy import so unit tests on pure parsers work even without PyAV

    options = {}
    if is_rtsp(source):
        options["rtsp_transport"] = transport
        # FFmpeg 5+ uses 'timeout' in microseconds for RTSP socket I/O
        options["timeout"] = str(int(timeout_sec * 1_000_000))
        if fast_start:
            options["analyzeduration"] = "0"
            options["probesize"] = "32768"

    log = logging.getLogger("cctv_probe.media")
    t0 = time.monotonic()
    log.debug("open %s transport=%s timeout=%ss fast_start=%s", mask_url(source), transport, timeout_sec, fast_start)
    try:
        container = av.open(source, options=options, timeout=timeout_sec)
    except Exception as exc:
        log.warning(
            "open FAILED after %.2fs: %s: %s (%s)", time.monotonic() - t0, type(exc).__name__, exc, mask_url(source)
        )
        raise
    video_streams = [s for s in container.streams if s.type == "video"]
    if not video_streams:
        container.close()
        log.warning("no video stream in %s", mask_url(source))
        raise ValueError("No video stream found in source.")

    video_stream = video_streams[0]
    codec_name = (video_stream.codec_context.name or "").lower()
    extradata = bytes(video_stream.codec_context.extradata) if video_stream.codec_context.extradata else None
    length_size = detect_length_size(extradata, codec_name)
    ctx = video_stream.codec_context
    log.debug(
        "opened in %.2fs: codec=%s profile=%s %sx%s rate=%s time_base=%s extradata=%sB framing=%s",
        time.monotonic() - t0,
        codec_name,
        getattr(ctx, "profile", None),
        ctx.width,
        ctx.height,
        video_stream.average_rate or video_stream.base_rate,
        video_stream.time_base,
        len(extradata or b""),
        f"length-prefixed {length_size}" if length_size else "Annex-B",
    )
    return container, video_stream, length_size
