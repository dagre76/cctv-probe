from cctv_probe.core.sei import AXIS_SIGNED_VIDEO_UUID, parse_sei_messages


def test_axis_signed_video_detection():
    body = AXIS_SIGNED_VIDEO_UUID + b"\x01\x02\x03\x04SIGNATURE_TLV"
    sei_payload = bytes([5, len(body)]) + body + b"\x80"
    findings = parse_sei_messages(sei_payload, packet_index=0)
    assert len(findings) == 1
    assert findings[0].vendor_match == "Axis Signed Video"
    assert findings[0].uuid == "5369676e-6564-2056-6964-656f2e2e2e30"


def test_reencoding_signature_detection():
    fake_uuid = bytes(range(16))
    body = fake_uuid + b"x264 - core 164 r3108 - H.264/MPEG-4 AVC codec"
    sei_payload = bytes([5, len(body)]) + body + b"\x80"
    findings = parse_sei_messages(sei_payload, packet_index=1)
    assert len(findings) == 1
    assert findings[0].reencoding_signature == "x264 software encoder"
