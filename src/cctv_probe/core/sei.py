from __future__ import annotations

import uuid as uuid_lib

from cctv_probe.core.nal import strip_emulation_prevention
from cctv_probe.models import SeiFinding

# Official Axis Signed Video UUID ("Signed Video...0")
AXIS_SIGNED_VIDEO_UUID = bytes.fromhex("5369676e656420566964656f2e2e2e30")

KNOWN_VENDORS_BY_UUID = {
    AXIS_SIGNED_VIDEO_UUID: "Axis Signed Video",
}

REENCODING_MARKERS = [
    (b"x264", "x264 software encoder"),
    (b"x265", "x265 software encoder"),
    (b"Lavc", "FFmpeg/libavcodec (Lavc)"),
    (b"HandBrake", "HandBrake transcoder"),
]

C2PA_MARKERS = [b"c2pa", b"jumb"]

SEI_TYPE_NAMES = {
    0: "buffering_period",
    1: "pic_timing",
    2: "pan_scan_rect",
    3: "filler_payload",
    4: "user_data_registered_itu_t_t35",
    5: "user_data_unregistered",
    6: "recovery_point",
    129: "active_parameter_sets",
    132: "decoded_picture_hash",
    137: "mastering_display_colour_volume",
}


def _safe_ascii(data: bytes, limit: int = 120) -> str | None:
    chunk = data[:limit]
    printable = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
    # Only return preview if there's at least some readable ASCII
    alnum_count = sum(1 for c in printable if c.isalnum())
    if alnum_count >= 4:
        return printable
    return None


def parse_sei_messages(nal_payload: bytes, packet_index: int = 0) -> list[SeiFinding]:
    """
    Decode one or more SEI messages contained in an H.264/H.265 SEI NAL payload.
    """
    rbsp = strip_emulation_prevention(nal_payload)
    findings: list[SeiFinding] = []
    i = 0
    n = len(rbsp)

    while i < n:
        # RBSP trailing stop bit (0x80) followed by zero padding
        if rbsp[i] == 0x80 and all(b == 0 for b in rbsp[i + 1 :]):
            break

        # Decode payloadType (sum of 0xFF bytes + final byte)
        payload_type = 0
        while i < n and rbsp[i] == 0xFF:
            payload_type += 255
            i += 1
        if i >= n:
            break
        payload_type += rbsp[i]
        i += 1

        # Decode payloadSize
        payload_size = 0
        while i < n and rbsp[i] == 0xFF:
            payload_size += 255
            i += 1
        if i >= n:
            break
        payload_size += rbsp[i]
        i += 1

        if payload_size < 0 or i + payload_size > n:
            # Truncated SEI payload; parse remaining bytes safely and stop
            payload = rbsp[i:]
            i = n
        else:
            payload = rbsp[i : i + payload_size]
            i += payload_size

        type_name = SEI_TYPE_NAMES.get(payload_type, f"sei_type_{payload_type}")
        uuid_str: str | None = None
        vendor_match: str | None = None
        reenc_match: str | None = None
        inspect_body = payload

        if payload_type == 5 and len(payload) >= 16:
            raw_uuid = payload[:16]
            uuid_str = str(uuid_lib.UUID(bytes=raw_uuid))
            vendor_match = KNOWN_VENDORS_BY_UUID.get(raw_uuid)
            inspect_body = payload[16:]

        # Check software re-encoding markers
        for marker, label in REENCODING_MARKERS:
            if marker in payload:
                reenc_match = label
                break

        # Check C2PA markers
        if vendor_match is None:
            for marker in C2PA_MARKERS:
                if marker in payload.lower():
                    vendor_match = "C2PA Manifest/Reference"
                    break

        findings.append(
            SeiFinding(
                payload_type=payload_type,
                payload_type_name=type_name,
                payload_size=len(payload),
                uuid=uuid_str,
                vendor_match=vendor_match,
                reencoding_signature=reenc_match,
                ascii_preview=_safe_ascii(inspect_body),
                hex_preview=payload[:32].hex(),
                packet_index=packet_index,
            )
        )

    return findings
