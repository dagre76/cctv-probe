from cctv_probe.core.nal import extract_nal_units, strip_emulation_prevention


def test_strip_emulation_prevention():
    raw = bytes([0x00, 0x00, 0x03, 0x01, 0xAA, 0x00, 0x00, 0x03, 0x00])
    assert strip_emulation_prevention(raw) == bytes([0x00, 0x00, 0x01, 0xAA, 0x00, 0x00, 0x00])


def test_split_annex_b_h264():
    # SPS (0x67), SEI (0x06), IDR (0x65)
    stream = b"\x00\x00\x00\x01\x67\x42\x00\x1e\x00\x00\x01\x06\x05\x02\xaa\xbb\x00\x00\x00\x01\x65\x88\x84"
    nals = extract_nal_units(stream, "h264")
    assert len(nals) == 3
    assert nals[0].nal_type == 7
    assert nals[1].is_sei is True
    assert nals[2].is_idr is True


def test_extract_hevc_length_prefixed():
    # HEVC PREFIX_SEI (nal_type 39 -> byte0 = 39 << 1 = 0x4E, byte1 = 0x01)
    sei_nal = b"\x4e\x01\x05\x02\x11\x22"
    # HEVC IDR_W_RADL (nal_type 19 -> byte0 = 19 << 1 = 0x26, byte1 = 0x01)
    idr_nal = b"\x26\x01\xaa\xbb"
    pkt = len(sei_nal).to_bytes(4, "big") + sei_nal + len(idr_nal).to_bytes(4, "big") + idr_nal
    nals = extract_nal_units(pkt, "hevc", length_size=4)
    assert len(nals) == 2
    assert nals[0].is_sei is True
    assert nals[1].is_idr is True
