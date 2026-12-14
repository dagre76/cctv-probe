from __future__ import annotations

import logging
import time
from collections import defaultdict

from cctv_probe.core.nal import extract_nal_units
from cctv_probe.core.sei import parse_sei_messages
from cctv_probe.ingest.reader import is_rtsp, mask_url, open_media
from cctv_probe.models import AuditReport, BitstreamMetrics, SeiFinding, SeiSummary, StreamInfo

_UNSET = object()


class BitstreamAccumulator:
    """Stateful accumulator for bitstream metrics and SEI findings (testable without PyAV)."""

    def __init__(self, codec: str, burst_window_ms: int = 50, is_live: bool = False):
        self.codec = codec.lower()
        self.burst_window_ms = max(10, burst_window_ms)
        self.is_live = is_live

        self.frames_total = 0
        self.i_frames_total = 0
        self.p_frames_total = 0
        self.i_frame_bytes: list[int] = []
        self.p_frame_bytes: list[int] = []

        self.gop_frames: list[int] = []
        self.gop_durations: list[float] = []
        self._frames_since_idr: int | None = None
        self._last_idr_time: float | None = None

        self.has_b_frames = False
        self.b_frame_reorders = 0
        self._max_pts: int | None = None
        self._last_dts: int | None = None
        self.timestamp_anomalies = 0

        self._last_arrival_ts: float | None = None
        self.arrival_deltas: list[float] = []
        self.first_ts: float | None = None  # camera clock (pts), for rates and GOP
        self.last_ts: float | None = None
        self._first_arrival: float | None = None
        self.untimed_frames = 0
        self.media_times: list[float] = []  # camera clock of each timed packet, for the sensor cadence
        self.warmup_sec = 1.0 if is_live else 0.0  # FFmpeg hands over probed frames in a burst at start

        self.bytes_total = 0
        self.burst_buckets: dict[int, int] = defaultdict(int)
        self.fps_1s_buckets: dict[int, int] = defaultdict(int)

        # SEI tracking
        self.total_sei_units = 0
        self.signed_video_count = 0
        self.signed_video_vendor: str | None = None
        self.c2pa_detected = False
        self.reencoding_signatures: set[str] = set()
        self.sei_type_counts: dict[str, int] = defaultdict(int)
        self.sample_findings: list[SeiFinding] = []

    def feed_packet(
        self,
        packet_bytes: bytes,
        ts_sec: float,
        pts: int | None = None,
        dts: int | None = None,
        length_size: int | None = None,
        is_keyframe_hint: bool = False,
        media_sec: object = _UNSET,
    ) -> None:
        """``ts_sec`` is the arrival time (live) or the file time.

        ``media_sec`` is the camera clock (pts in seconds). When it is not given,
        ``ts_sec`` is used; when it is given as None (packet without pts), the
        packet counts for sizes and SEI but not for timing.
        """
        timed = media_sec is not None
        media = ts_sec if media_sec is _UNSET else (media_sec if timed else (self.last_ts or 0.0))
        if timed:
            if self.first_ts is None or media < self.first_ts:
                self.first_ts = media
            if self.last_ts is None or media > self.last_ts:
                self.last_ts = media

        pkt_len = len(packet_bytes)
        self.bytes_total += pkt_len

        if self._first_arrival is None:
            self._first_arrival = ts_sec
        in_warmup = (ts_sec - self._first_arrival) < self.warmup_sec
        if not in_warmup:
            if self._last_arrival_ts is not None:
                delta = ts_sec - self._last_arrival_ts
                if delta >= 0:
                    self.arrival_deltas.append(delta)
            # Bucket for micro-burst calculation (network arrival)
            rel_ms = max(0.0, (ts_sec - self._first_arrival - self.warmup_sec) * 1000.0)
            self.burst_buckets[int(rel_ms // self.burst_window_ms)] += pkt_len
        self._last_arrival_ts = ts_sec

        # Bucket for 1-second FPS stability (camera clock)
        if timed:
            if not in_warmup:
                self.media_times.append(media)
            sec_idx = int(max(0.0, media - self.first_ts))
            self.fps_1s_buckets[sec_idx] += 1
        else:
            self.untimed_frames += 1
        ts_sec = media  # GOP timing below uses the camera clock

        # DTS / PTS checks (B-frames & anomalies)
        if dts is not None:
            if self._last_dts is not None and dts < self._last_dts:
                self.timestamp_anomalies += 1
            self._last_dts = dts

        # B-frames are detected only from presentation-order reordering.
        # A constant pts/dts offset (common in MP4 exports) is not evidence of B-frames.
        if pts is not None:
            if self._max_pts is not None and pts < self._max_pts:
                self.has_b_frames = True
                self.b_frame_reorders += 1
            elif self._max_pts is None or pts > self._max_pts:
                self._max_pts = pts

        # Parse NAL units
        nals = extract_nal_units(packet_bytes, self.codec, length_size=length_size)
        is_idr = any(n.is_idr for n in nals) or is_keyframe_hint
        has_vcl = any(n.is_vcl for n in nals) or is_keyframe_hint

        for nal in nals:
            if nal.is_sei:
                sei_msgs = parse_sei_messages(nal.payload, packet_index=self.frames_total)
                for msg in sei_msgs:
                    self.total_sei_units += 1
                    self.sei_type_counts[f"{msg.payload_type} ({msg.payload_type_name})"] += 1
                    if msg.vendor_match == "Axis Signed Video":
                        self.signed_video_count += 1
                        self.signed_video_vendor = msg.vendor_match
                    elif msg.vendor_match == "C2PA Manifest/Reference":
                        self.c2pa_detected = True
                    if msg.reencoding_signature:
                        self.reencoding_signatures.add(msg.reencoding_signature)
                    if len(self.sample_findings) < 25:
                        self.sample_findings.append(msg)

        if has_vcl or pkt_len > 0:
            self.frames_total += 1
            if is_idr:
                self.i_frames_total += 1
                self.i_frame_bytes.append(pkt_len)
                if self._frames_since_idr is not None and self._frames_since_idr > 0:
                    self.gop_frames.append(self._frames_since_idr)
                if self._last_idr_time is not None and ts_sec > self._last_idr_time:
                    self.gop_durations.append(ts_sec - self._last_idr_time)
                self._frames_since_idr = 1
                self._last_idr_time = ts_sec
            else:
                self.p_frames_total += 1
                self.p_frame_bytes.append(pkt_len)
                if self._frames_since_idr is not None:
                    self._frames_since_idr += 1

    def finalize(self) -> tuple[BitstreamMetrics, SeiSummary, list[str]]:
        duration = 0.0
        if self.first_ts is not None and self.last_ts is not None:
            duration = max(0.001, self.last_ts - self.first_ts)

        # Frames span (n-1) intervals between the first and the last timestamp.
        timed_frames = self.frames_total - self.untimed_frames
        fps_avg = (timed_frames - 1) / duration if duration > 0 and timed_frames > 1 else 0.0

        # Trim first/last partial seconds for min/max 1s FPS if we have >= 3 seconds
        sec_keys = sorted(self.fps_1s_buckets.keys())
        if len(sec_keys) >= 3:
            stable_fps = [self.fps_1s_buckets[k] for k in sec_keys[1:-1]]
        else:
            stable_fps = [self.fps_1s_buckets[k] for k in sec_keys] or [0]
        fps_min = float(min(stable_fps))
        fps_max = float(max(stable_fps))

        # Reception gaps (> 3x average frame interval and > 150ms)
        gap_threshold = max(0.15, (3.0 / fps_avg) if fps_avg > 1.0 else 0.5)
        reception_gaps = sum(1 for d in self.arrival_deltas if d > gap_threshold)

        # Bitrate & 50ms micro-bursts
        span = duration + (1.0 / fps_avg if fps_avg > 0 else 0.0)  # include the last frame's duration
        bitrate_avg_mbps = (self.bytes_total * 8.0) / (span * 1_000_000.0) if span > 0 else 0.0
        window_sec = self.burst_window_ms / 1000.0
        max_bucket = max(self.burst_buckets.keys()) if self.burst_buckets else 0
        burst_values = [
            (self.burst_buckets.get(idx, 0) * 8.0) / (window_sec * 1_000_000.0) for idx in range(max_bucket + 1)
        ]
        bitrate_peak_mbps = max(burst_values) if burst_values else 0.0
        par = (bitrate_peak_mbps / bitrate_avg_mbps) if bitrate_avg_mbps > 0 else 0.0

        # Downsample burst series to max 120 points for SVG chart (preserving peaks)
        if len(burst_values) > 120:
            step = len(burst_values) / 120.0
            series = [
                round(max(burst_values[int(k * step) : max(int((k + 1) * step), int(k * step) + 1)]), 2)
                for k in range(120)
            ]
        else:
            series = [round(v, 2) for v in burst_values]

        gop_avg = sum(self.gop_frames) / len(self.gop_frames) if self.gop_frames else 0.0
        gop_min = min(self.gop_frames) if self.gop_frames else 0
        gop_max = max(self.gop_frames) if self.gop_frames else 0
        gop_sec_avg = sum(self.gop_durations) / len(self.gop_durations) if self.gop_durations else 0.0

        i_avg_kb = (sum(self.i_frame_bytes) / len(self.i_frame_bytes) / 1024.0) if self.i_frame_bytes else 0.0
        p_avg_kb = (sum(self.p_frame_bytes) / len(self.p_frame_bytes) / 1024.0) if self.p_frame_bytes else 0.0

        burst_measured = self.is_live
        if not burst_measured:
            # On a file the timestamps are presentation times, not network arrival:
            # a "burst" there says nothing about switch buffers, so it is not reported.
            bitrate_peak_mbps, par, series = 0.0, 0.0, []

        metrics = BitstreamMetrics(
            duration_sec=round(duration, 2),
            frames_total=self.frames_total,
            i_frames_total=self.i_frames_total,
            p_frames_total=self.p_frames_total,
            fps_avg=round(fps_avg, 2),
            fps_min_1s=round(fps_min, 2),
            fps_max_1s=round(fps_max, 2),
            gop_frames_avg=round(gop_avg, 2),
            gop_frames_min=gop_min,
            gop_frames_max=gop_max,
            gop_sec_avg=round(gop_sec_avg, 2),
            has_b_frames=self.has_b_frames,
            b_frame_reorders=self.b_frame_reorders,
            bitrate_avg_mbps=round(bitrate_avg_mbps, 3),
            burst_window_ms=self.burst_window_ms,
            bitrate_peak_mbps=round(bitrate_peak_mbps, 3),
            peak_to_average_ratio=round(par, 2),
            i_frame_avg_kb=round(i_avg_kb, 2),
            p_frame_avg_kb=round(p_avg_kb, 2),
            timestamp_anomalies=self.timestamp_anomalies,
            reception_gaps=reception_gaps,
            burst_series_mbps=series,
            burst_measured=burst_measured,
        )

        # Signed video coverage relative to GOP/IDR count
        gop_denom = max(self.i_frames_total, 1)
        signed_coverage = min(1.0, self.signed_video_count / gop_denom) if self.signed_video_count > 0 else 0.0

        sei_summary = SeiSummary(
            total_sei_units=self.total_sei_units,
            signed_video_detected=self.signed_video_count > 0,
            signed_video_vendor=self.signed_video_vendor,
            signed_video_count=self.signed_video_count,
            signed_video_gop_coverage=round(signed_coverage, 2),
            c2pa_detected=self.c2pa_detected,
            reencoding_signatures=sorted(self.reencoding_signatures),
            sei_type_counts=dict(self.sei_type_counts),
            sample_findings=self.sample_findings,
        )

        warnings: list[str] = []
        if burst_measured and par > 4.0:
            warnings.append(
                f"High I-frame micro-burst detected: PAR {par:.2f}x ({bitrate_peak_mbps:.2f} Mbps peak on {self.burst_window_ms}ms window vs {bitrate_avg_mbps:.2f} Mbps avg)."
            )
        if self.has_b_frames:
            warnings.append(
                "B-frames detected in bitstream: increases glass-to-glass latency (unsuitable for responsive PTZ control)."
            )
        if gop_sec_avg > 3.0:
            warnings.append(
                f"Long GOP interval ({gop_sec_avg:.2f}s avg): slows VMS seeking and increases packet-loss blast radius."
            )
        if gop_sec_avg and gop_sec_avg < 0.5 and gop_avg < 10 and self.i_frames_total >= 3:
            warnings.append(
                f"Very short GOP: a key frame every {gop_avg:.0f} frames ({gop_sec_avg:.2f}s). Key frames take most "
                "of the bandwidth and storage; 1-2 s (25-50 frames at 25 fps) is the usual setting."
            )
        p_avg_bytes = (sum(self.p_frame_bytes) / len(self.p_frame_bytes)) if self.p_frame_bytes else None
        if p_avg_bytes is not None and len(self.p_frame_bytes) >= 20 and p_avg_bytes < 100:
            warnings.append(
                f"Inter frames are almost empty ({p_avg_bytes:.0f} bytes on average): the picture does not change "
                "at all. Lens covered, very dark scene, uniform or grey image, or frozen encoder: check the live view."
            )
        if self.is_live and len(self.media_times) >= 21:
            from cctv_probe.bench.monitor import _sensor_rate

            times = sorted(self.media_times)
            deltas = [b - a for a, b in zip(times, times[1:], strict=False) if b > a]
            hz = _sensor_rate(deltas)
            if hz and fps_avg and abs(hz - fps_avg) > 1:
                warnings.append(
                    f"Uneven frame cadence: the sensor runs at {hz:g} Hz and the camera gets {fps_avg:.0f} fps by "
                    "dropping frames on a regular cadence (slightly jerky motion). On 50 Hz mains set the capture "
                    "mode to 50/25 Hz."
                )
        if self.reencoding_signatures:
            sigs = ", ".join(sorted(self.reencoding_signatures))
            if self.is_live:
                warnings.append(
                    f"Software encoder signature in SEI ({sigs}): this stream comes from a software encoder "
                    "(re-streamer or transcoder), not from a camera's own encoder."
                )
            else:
                warnings.append(
                    f"Software re-encoding signature found in SEI ({sigs}): clip may not be a native NVR export."
                )
        if sei_summary.signed_video_detected and signed_coverage < 0.9:
            warnings.append(
                f"Signed Video SEI present but coverage is only {signed_coverage * 100:.0f}% of GOPs: possible dropped frames or stream splice."
            )
        if reception_gaps > 0 and self.is_live:
            warnings.append(f"Detected {reception_gaps} reception gap(s) exceeding {gap_threshold * 1000:.0f}ms.")
        if self.timestamp_anomalies > 0:
            warnings.append(f"Detected {self.timestamp_anomalies} non-monotonic DTS timestamp anomaly(ies).")

        return metrics, sei_summary, warnings


SOFTWARE_TAGS = (
    ("lavf", "FFmpeg/libavformat (Lavf)"),
    ("lavc", "FFmpeg/libavcodec (Lavc)"),
    ("handbrake", "HandBrake transcoder"),
    ("x264", "x264 software encoder"),
    ("x265", "x265 software encoder"),
)


def _container_encoder(container, video_stream) -> str | None:
    """Return the 'encoder' metadata tag of the file or of the video stream, if any."""
    for meta in (getattr(container, "metadata", None), getattr(video_stream, "metadata", None)):
        if meta:
            for key in ("encoder", "ENCODER", "writing_application"):
                if meta.get(key):
                    return str(meta[key])[:80]
    return None


def _software_marker(tag: str) -> str | None:
    low = tag.lower()
    for needle, label in SOFTWARE_TAGS:
        if needle in low:
            return label
    return None


def run_audit(
    source: str,
    duration: float = 30.0,
    transport: str = "tcp",
    burst_window_ms: int = 50,
    timeout_sec: float = 10.0,
) -> AuditReport:
    """Execute a full bitstream + SEI audit on a live RTSP URL or local media file."""
    log = logging.getLogger("cctv_probe.audit")
    live = is_rtsp(source)
    log.info("audit start: %s duration=%ss transport=%s", mask_url(source), duration, transport)
    container, video_stream, length_size = open_media(
        source, transport=transport, timeout_sec=timeout_sec, fast_start=True
    )

    try:
        ctx = video_stream.codec_context
        codec_name = (ctx.name or "h264").lower()
        declared_fps = float(video_stream.average_rate) if video_stream.average_rate else None
        stream_info = StreamInfo(
            codec=codec_name,
            profile=str(ctx.profile) if getattr(ctx, "profile", None) else None,
            width=ctx.width or 0,
            height=ctx.height or 0,
            transport=transport if live else "file",
            declared_fps=round(declared_fps, 2) if declared_fps else None,
        )

        acc = BitstreamAccumulator(codec=codec_name, burst_window_ms=burst_window_ms, is_live=live)
        start_wall = time.monotonic()
        time_base = float(video_stream.time_base) if video_stream.time_base else 1.0 / 90000.0

        for packet in container.demux(video_stream):
            if packet.dts is None and packet.pts is None and packet.size == 0:
                continue
            raw_bytes = bytes(packet)
            if not raw_bytes:
                continue

            now = time.monotonic()
            ref_media = packet.pts if packet.pts is not None else packet.dts
            media_sec = ref_media * time_base if ref_media is not None else None
            if live:
                ts_sec = now
            else:
                ref_ts = packet.dts if packet.dts is not None else (packet.pts or 0)
                ts_sec = ref_ts * time_base

            acc.feed_packet(
                packet_bytes=raw_bytes,
                ts_sec=ts_sec,
                pts=packet.pts,
                dts=packet.dts,
                length_size=length_size,
                is_keyframe_hint=bool(packet.is_keyframe),
                media_sec=media_sec if live else None,
            )

            if live and (now - start_wall) >= duration:
                break

        metrics, sei_summary, warnings = acc.finalize()
        encoder_tag = _container_encoder(container, video_stream)
        if encoder_tag:
            metrics.container_encoder = encoder_tag
            marker = _software_marker(encoder_tag)
            if marker and marker not in sei_summary.reencoding_signatures:
                sei_summary.reencoding_signatures.append(marker)
                warnings.append(
                    f"Container written by software tool ({encoder_tag}): file was re-muxed or re-encoded after export."
                )
        log.info(
            "audit end: frames=%s fps=%s (%s-%s) gop=%sf/%ss b_frames=%s bitrate=%sMbps peak=%sMbps par=%s "
            "ts_anomalies=%s gaps=%s sei=%s signed=%s reencoding=%s",
            metrics.frames_total,
            metrics.fps_avg,
            metrics.fps_min_1s,
            metrics.fps_max_1s,
            metrics.gop_frames_avg,
            metrics.gop_sec_avg,
            metrics.has_b_frames,
            metrics.bitrate_avg_mbps,
            metrics.bitrate_peak_mbps,
            metrics.peak_to_average_ratio,
            metrics.timestamp_anomalies,
            metrics.reception_gaps,
            sei_summary.total_sei_units,
            sei_summary.signed_video_detected,
            sei_summary.reencoding_signatures,
        )
        for w in warnings:
            log.info("audit warning: %s", w)
        return AuditReport(
            target=mask_url(source),
            source_type="rtsp" if live else "file",
            stream_info=stream_info,
            bitstream=metrics,
            sei=sei_summary,
            warnings=warnings,
        )
    except Exception:
        log.exception("audit failed")
        raise
    finally:
        container.close()
