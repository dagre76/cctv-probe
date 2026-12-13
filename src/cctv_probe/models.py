from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field


class StreamInfo(BaseModel):
    codec: str = "unknown"
    profile: str | None = None
    width: int = 0
    height: int = 0
    transport: str | None = None
    declared_fps: float | None = None


class SeiFinding(BaseModel):
    payload_type: int
    payload_type_name: str
    payload_size: int
    uuid: str | None = None
    vendor_match: str | None = None
    reencoding_signature: str | None = None
    ascii_preview: str | None = None
    hex_preview: str | None = None
    packet_index: int = 0


class SeiSummary(BaseModel):
    total_sei_units: int = 0
    signed_video_detected: bool = False
    signed_video_vendor: str | None = None
    signed_video_count: int = 0
    signed_video_gop_coverage: float = 0.0
    c2pa_detected: bool = False
    reencoding_signatures: list[str] = Field(default_factory=list)
    sei_type_counts: dict[str, int] = Field(default_factory=dict)
    sample_findings: list[SeiFinding] = Field(default_factory=list)


class BitstreamMetrics(BaseModel):
    duration_sec: float = 0.0
    frames_total: int = 0
    i_frames_total: int = 0
    p_frames_total: int = 0
    fps_avg: float = 0.0
    fps_min_1s: float = 0.0
    fps_max_1s: float = 0.0
    gop_frames_avg: float = 0.0
    gop_frames_min: int = 0
    gop_frames_max: int = 0
    gop_sec_avg: float = 0.0
    has_b_frames: bool = False
    b_frame_reorders: int = 0
    bitrate_avg_mbps: float = 0.0
    burst_window_ms: int = 50
    bitrate_peak_mbps: float = 0.0
    peak_to_average_ratio: float = 0.0
    i_frame_avg_kb: float = 0.0
    p_frame_avg_kb: float = 0.0
    timestamp_anomalies: int = 0
    reception_gaps: int = 0
    burst_series_mbps: list[float] = Field(default_factory=list)
    burst_measured: bool = True
    container_encoder: str | None = None


class AuditReport(BaseModel):
    tool_version: str = Field(default_factory=lambda: __import__("cctv_probe").__version__)
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    target: str
    source_type: str  # "rtsp" or "file"
    stream_info: StreamInfo = Field(default_factory=StreamInfo)
    bitstream: BitstreamMetrics = Field(default_factory=BitstreamMetrics)
    sei: SeiSummary = Field(default_factory=SeiSummary)
    warnings: list[str] = Field(default_factory=list)
