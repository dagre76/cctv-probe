from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NalUnit:
    codec: str
    nal_type: int
    payload: bytes  # Payload AFTER the 1-byte (H.264) or 2-byte (H.265) NAL header
    is_idr: bool
    is_sei: bool
    is_vcl: bool


def strip_emulation_prevention(data: bytes) -> bytes:
    """Remove H.264/H.265 emulation prevention bytes (0x00 0x00 0x03 -> 0x00 0x00)."""
    if b"\x00\x00\x03" not in data:
        return data
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        if i + 2 < n and data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 3:
            out.append(0)
            out.append(0)
            i += 3
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


def split_annex_b(data: bytes) -> list[bytes]:
    """Split an Annex-B byte stream into raw NAL units (without start codes)."""
    nals: list[bytes] = []

    def find_start_code(buf: bytes, start: int) -> tuple[int, int]:
        pos = start
        length = len(buf)
        while pos < length - 2:
            idx = buf.find(b"\x00\x00", pos)
            if idx == -1 or idx >= length - 2:
                return -1, 0
            if buf[idx + 2] == 1:
                return idx, 3
            if idx + 3 < length and buf[idx + 2] == 0 and buf[idx + 3] == 1:
                return idx, 4
            pos = idx + 1
        return -1, 0

    sc_pos, sc_len = find_start_code(data, 0)
    if sc_pos == -1:
        return [data] if data else []

    while sc_pos != -1:
        nal_start = sc_pos + sc_len
        next_pos, next_len = find_start_code(data, nal_start)
        if next_pos == -1:
            nal = data[nal_start:]
        else:
            nal = data[nal_start:next_pos]
        if nal:
            nals.append(nal)
        sc_pos, sc_len = next_pos, next_len

    return nals


def split_length_prefixed(data: bytes, length_size: int = 4) -> list[bytes]:
    """Split an AVCC/HVCC length-prefixed packet into raw NAL units."""
    nals: list[bytes] = []
    i = 0
    n = len(data)
    while i + length_size <= n:
        nal_len = int.from_bytes(data[i : i + length_size], "big")
        i += length_size
        if nal_len <= 0 or i + nal_len > n:
            break
        nals.append(data[i : i + nal_len])
        i += nal_len
    return nals


def _has_annex_b_start_code(data: bytes) -> bool:
    return data.startswith(b"\x00\x00\x01") or data.startswith(b"\x00\x00\x00\x01")


def extract_nal_units(
    packet_bytes: bytes,
    codec: str,
    length_size: int | None = None,
) -> list[NalUnit]:
    """Parse a raw H.264 or H.265 packet into structured NalUnit objects."""
    if not packet_bytes:
        return []

    codec_norm = codec.lower()
    is_hevc = codec_norm in ("hevc", "h265", "hvc1", "hev1")

    if length_size is not None and not _has_annex_b_start_code(packet_bytes):
        raw_nals = split_length_prefixed(packet_bytes, length_size)
    else:
        raw_nals = split_annex_b(packet_bytes)

    units: list[NalUnit] = []
    for raw in raw_nals:
        if not raw:
            continue
        if is_hevc:
            if len(raw) < 2:
                continue
            nal_type = (raw[0] >> 1) & 0x3F
            payload = raw[2:]
            # HEVC IDR_W_RADL (19), IDR_N_LP (20). CRA (21) is a random-access point
            # but not an IDR: counting it would shorten the measured GOP.
            is_idr = nal_type in (19, 20)
            # PREFIX_SEI_NUT (39), SUFFIX_SEI_NUT (40)
            is_sei = nal_type in (39, 40)
            is_vcl = 0 <= nal_type <= 31
            units.append(NalUnit("hevc", nal_type, payload, is_idr, is_sei, is_vcl))
        else:
            nal_type = raw[0] & 0x1F
            payload = raw[1:]
            is_idr = nal_type == 5
            is_sei = nal_type == 6
            is_vcl = 1 <= nal_type <= 5
            units.append(NalUnit("h264", nal_type, payload, is_idr, is_sei, is_vcl))

    return units
