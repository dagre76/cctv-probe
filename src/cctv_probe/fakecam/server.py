"""A small RTSP test camera.

It streams a synthetic H.264 picture (moving bar, frame counter blocks) over
RTSP with RTP interleaved on TCP, and it can imitate the two behaviours that
matter for `cctv-probe bench`:

* a session limit: SETUP beyond ``max_sessions`` is refused with
  ``453 Not Enough Bandwidth`` (what many cameras answer when they are full);
* overload: when more than ``degrade_after`` sessions are playing, the camera
  switches to a lower-quality encoding and skips frames, as an overloaded
  encoder would.

It exists to test cctv-probe without real cameras (and in CI). It is not a camera
simulator for VMS testing: there is no ONVIF, no UDP transport, no auth.
"""

from __future__ import annotations

import base64
import random
import socket
import socketserver
import struct
import threading
import time
from dataclasses import dataclass, field
from fractions import Fraction

RTP_PAYLOAD_TYPE = 96
MAX_RTP_PAYLOAD = 1400


# --------------------------------------------------------------------------- encoding


@dataclass
class EncodedClip:
    width: int
    height: int
    fps: int
    gop: int
    frames: list[bytes]  # one Annex-B access unit per frame
    keyframes: list[bool]
    sps: bytes
    pps: bytes


def _split_nals(au: bytes) -> list[bytes]:
    out: list[bytes] = []
    i, n = 0, len(au)
    starts = []
    while i < n - 3:
        if au[i] == 0 and au[i + 1] == 0 and (au[i + 2] == 1 or (au[i + 2] == 0 and i + 3 < n and au[i + 3] == 1)):
            sc = 3 if au[i + 2] == 1 else 4
            starts.append((i, sc))
            i += sc
        else:
            i += 1
    for k, (pos, sc) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else n
        nal = au[pos + sc : end]
        if nal:
            out.append(nal)
    return out


def encode_clip(
    width: int = 640,
    height: int = 360,
    fps: int = 25,
    seconds: int = 4,
    gop: int | None = None,
    bitrate_kbps: int = 1500,
) -> EncodedClip:
    """Encode a looping synthetic clip with PyAV's libx264 (no B-frames, fixed GOP)."""
    import av

    gop = gop or fps
    ctx = av.CodecContext.create("libx264", "w")
    ctx.width, ctx.height = width, height
    ctx.pix_fmt = "yuv420p"
    ctx.framerate = fps
    ctx.time_base = Fraction(1, fps)
    ctx.bit_rate = bitrate_kbps * 1000
    ctx.options = {
        "preset": "veryfast",
        "tune": "zerolatency",
        "g": str(gop),
        "keyint_min": str(gop),
        "sc_threshold": "0",
        "bf": "0",
    }
    rng = random.Random(7)
    base_rows = []
    for row in range(height):
        base = 60 + (row * 120) // height
        base_rows.append(bytearray((base + rng.randrange(0, 24)) & 0xFF for _ in range(width)))
    frames: list[bytes] = []
    keys: list[bool] = []
    total = fps * seconds
    for idx in range(total + 4):
        frame = av.VideoFrame(width, height, "yuv420p")
        y, u, v = frame.planes
        bar_x = (idx * 8) % max(1, width - 48)
        pad = b"\x00" * (y.line_size - width)
        rows = bytearray()
        for row in range(height):
            line = base_rows[(row + idx) % height]
            if 120 <= row < 240:
                line = bytearray(line)
                line[bar_x : bar_x + 48] = b"\xeb" * 48
            rows += line
            rows += pad
        y.update(bytes(rows))
        ch = height // 2
        u.update(bytes([128 - (idx % 40)]) * (u.line_size * ch))
        v.update(bytes([128 + (idx % 40)]) * (v.line_size * ch))
        frame.pts = idx
        for pkt in ctx.encode(frame):
            frames.append(bytes(pkt))
            keys.append(bool(pkt.is_keyframe))
    for pkt in ctx.encode(None):
        frames.append(bytes(pkt))
        keys.append(bool(pkt.is_keyframe))
    frames, keys = frames[:total], keys[:total]

    sps = pps = b""
    for nal in _split_nals(frames[0]):
        t = nal[0] & 0x1F
        if t == 7 and not sps:
            sps = nal
        elif t == 8 and not pps:
            pps = nal
    if not sps or not pps:
        raise RuntimeError("encoder did not emit SPS/PPS")
    return EncodedClip(width, height, fps, gop, frames, keys, sps, pps)


# --------------------------------------------------------------------------- RTP


def packetize(au: bytes, seq: int, ts: int, ssrc: int) -> tuple[list[bytes], int]:
    """Packetize one Annex-B access unit as RTP (RFC 6184, single NAL + FU-A)."""
    nals = [n for n in _split_nals(au) if (n[0] & 0x1F) not in (9,)]  # drop AUD
    pkts: list[bytes] = []
    for k, nal in enumerate(nals):
        last_nal = k == len(nals) - 1
        if len(nal) <= MAX_RTP_PAYLOAD:
            chunks = [(nal, last_nal)]
        else:
            hdr, body = nal[0], nal[1:]
            fu_ind = (hdr & 0xE0) | 28
            ntype = hdr & 0x1F
            parts = [body[i : i + MAX_RTP_PAYLOAD - 2] for i in range(0, len(body), MAX_RTP_PAYLOAD - 2)]
            chunks = []
            for j, part in enumerate(parts):
                s = 0x80 if j == 0 else 0
                e = 0x40 if j == len(parts) - 1 else 0
                chunks.append((bytes([fu_ind, s | e | ntype]) + part, last_nal and j == len(parts) - 1))
        for payload, marker in chunks:
            b1 = (0x80 if marker else 0) | RTP_PAYLOAD_TYPE
            header = struct.pack("!BBHII", 0x80, b1, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc)
            pkts.append(header + payload)
            seq += 1
    return pkts, seq


# --------------------------------------------------------------------------- server


@dataclass
class Session:
    sid: str
    sock: socket.socket
    lock: threading.Lock
    channel: int = 0
    playing: bool = False
    waiting_key: bool = True
    seq: int = field(default_factory=lambda: random.randrange(0, 65535))
    ts_base: int = field(default_factory=lambda: random.randrange(0, 2**31))
    ssrc: int = field(default_factory=lambda: random.randrange(1, 2**32 - 1))
    alive: bool = True


class FakeCamera:
    """RTSP server state shared by all client connections."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8554,
        max_sessions: int = 8,
        degrade_after: int | None = None,
        width: int = 640,
        height: int = 360,
        fps: int = 25,
        bitrate_kbps: int = 1500,
        path: str = "cam",
    ):
        self.host, self.port, self.path = host, port, path.strip("/")
        self.max_sessions = max_sessions
        self.degrade_after = degrade_after
        self.hq = encode_clip(width, height, fps, bitrate_kbps=bitrate_kbps)
        self.lq = encode_clip(width, height, fps, bitrate_kbps=max(200, bitrate_kbps // 3))
        self.fps = fps
        self.sessions: dict[str, Session] = {}
        self.slock = threading.Lock()
        self._stop = threading.Event()
        self._server: socketserver.ThreadingTCPServer | None = None
        self._threads: list[threading.Thread] = []

    # -- lifecycle
    @property
    def url(self) -> str:
        return f"rtsp://{self.host}:{self.port}/{self.path}"

    def start(self) -> FakeCamera:
        cam = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):  # noqa: D401
                try:
                    cam._handle_client(self.request)
                except OSError:  # connection reset or broken pipe: the client left
                    pass

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self._server = socketserver.ThreadingTCPServer((self.host, self.port), Handler)
        self._server.daemon_threads = True
        if self.port == 0:
            self.port = self._server.server_address[1]
        t1 = threading.Thread(target=self._server.serve_forever, daemon=True)
        t2 = threading.Thread(target=self._broadcast, daemon=True)
        for t in (t1, t2):
            t.start()
            self._threads.append(t)
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    # -- state
    def playing_count(self) -> int:
        with self.slock:
            return sum(1 for s in self.sessions.values() if s.playing and s.alive)

    def overloaded(self) -> bool:
        return self.degrade_after is not None and self.playing_count() > self.degrade_after

    # -- RTSP
    def _sdp(self) -> str:
        clip = self.hq
        plid = clip.sps[1:4].hex()
        sprop = base64.b64encode(clip.sps).decode() + "," + base64.b64encode(clip.pps).decode()
        return (
            "v=0\r\n"
            f"o=- 0 0 IN IP4 {self.host}\r\n"
            "s=cctv-probe fakecam\r\n"
            f"c=IN IP4 {self.host}\r\n"
            "t=0 0\r\n"
            "a=control:*\r\n"
            f"m=video 0 RTP/AVP {RTP_PAYLOAD_TYPE}\r\n"
            f"a=rtpmap:{RTP_PAYLOAD_TYPE} H264/90000\r\n"
            f"a=fmtp:{RTP_PAYLOAD_TYPE} packetization-mode=1;profile-level-id={plid};sprop-parameter-sets={sprop}\r\n"
            f"a=framerate:{self.fps}\r\n"
            "a=control:trackID=0\r\n"
        )

    def _handle_client(self, sock: socket.socket) -> None:
        sock.settimeout(1.0)
        wlock = threading.Lock()
        buf = b""
        my_sessions: list[str] = []
        try:
            while not self._stop.is_set():
                try:
                    chunk = sock.recv(65536)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while buf:
                    if buf[:1] == b"$":  # interleaved RTCP from the client: skip
                        if len(buf) < 4:
                            break
                        ln = struct.unpack("!H", buf[2:4])[0]
                        if len(buf) < 4 + ln:
                            break
                        buf = buf[4 + ln :]
                        continue
                    end = buf.find(b"\r\n\r\n")
                    if end < 0:
                        break
                    head = buf[:end].decode("latin-1")
                    buf = buf[end + 4 :]
                    clen = 0
                    for line in head.split("\r\n")[1:]:
                        if line.lower().startswith("content-length:"):
                            clen = int(line.split(":", 1)[1])
                    buf = buf[clen:]
                    reply = self._respond(head, sock, wlock, my_sessions)
                    try:
                        with wlock:
                            sock.sendall(reply.encode("latin-1"))
                    except OSError:  # client went away
                        return
        finally:
            with self.slock:
                for sid in my_sessions:
                    s = self.sessions.pop(sid, None)
                    if s:
                        s.alive = False
            try:
                sock.close()
            except OSError:
                pass

    def _respond(self, head: str, sock: socket.socket, wlock: threading.Lock, mine: list[str]) -> str:
        lines = head.split("\r\n")
        method, uri = (lines[0].split(" ") + ["", ""])[:2]
        hdrs = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdrs[k.strip().lower()] = v.strip()
        cseq = hdrs.get("cseq", "0")

        def ok(extra: str = "", body: str = "", code: str = "200 OK") -> str:
            out = f"RTSP/1.0 {code}\r\nCSeq: {cseq}\r\nServer: cctv-probe-fakecam\r\n" + extra
            if body:
                out += f"Content-Length: {len(body.encode())}\r\n\r\n{body}"
            else:
                out += "\r\n"
            return out

        if method == "OPTIONS":
            return ok("Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN, GET_PARAMETER\r\n")
        if method == "DESCRIBE":
            base = uri.rstrip("/") + "/"
            return ok(f"Content-Base: {base}\r\nContent-Type: application/sdp\r\n", self._sdp())
        if method == "SETUP":
            transport = hdrs.get("transport", "")
            if "interleaved" not in transport and "TCP" not in transport.upper():
                return ok(code="461 Unsupported Transport")
            with self.slock:
                active = sum(1 for s in self.sessions.values() if s.alive)
                if active >= self.max_sessions:
                    return ok(code="453 Not Enough Bandwidth")
                sid = f"{random.randrange(10**7, 10**8)}"
                ch = 0
                if "interleaved=" in transport:
                    try:
                        ch = int(transport.split("interleaved=")[1].split("-")[0].split(";")[0])
                    except ValueError:
                        ch = 0
                self.sessions[sid] = Session(sid=sid, sock=sock, lock=wlock, channel=ch)
                mine.append(sid)
            return ok(f"Transport: RTP/AVP/TCP;unicast;interleaved={ch}-{ch + 1}\r\nSession: {sid};timeout=60\r\n")
        if method == "PLAY":
            sid = hdrs.get("session", "").split(";")[0]
            with self.slock:
                s = self.sessions.get(sid)
                if s:
                    s.playing = True
                    s.waiting_key = True
            if not s:
                return ok(code="454 Session Not Found")
            return ok(f"Session: {sid}\r\nRange: npt=0.000-\r\n")
        if method == "TEARDOWN":
            sid = hdrs.get("session", "").split(";")[0]
            with self.slock:
                s = self.sessions.pop(sid, None)
                if s:
                    s.alive = False
            return ok()
        if method == "GET_PARAMETER":
            return ok()
        return ok(code="501 Not Implemented")

    # -- media clock
    def _broadcast(self) -> None:
        interval = 1.0 / self.fps
        n = len(self.hq.frames)
        idx = 0
        tick = 0
        next_t = time.monotonic()
        while not self._stop.is_set():
            next_t += interval
            frame_i = idx % n
            overloaded = self.overloaded()
            if self.hq.keyframes[frame_i]:
                # Like a real encoder, change quality only at a GOP boundary.
                clip = self.lq if overloaded else self.hq
            elif idx == 0:
                clip = self.hq
            # An overloaded encoder skips frames: drop one frame in three (never a keyframe).
            skip = overloaded and not clip.keyframes[frame_i] and (tick % 3 == 1)
            if not skip:
                au = clip.frames[frame_i]
                is_key = clip.keyframes[frame_i]
                with self.slock:
                    targets = [s for s in self.sessions.values() if s.playing and s.alive]
                for s in targets:
                    if s.waiting_key:
                        if not is_key:
                            continue
                        s.waiting_key = False
                    ts = s.ts_base + int(idx * 90000 / self.fps)
                    pkts, s.seq = packetize(au, s.seq, ts, s.ssrc)
                    data = b"".join(b"$" + bytes([s.channel]) + struct.pack("!H", len(p)) + p for p in pkts)
                    try:
                        with s.lock:
                            s.sock.sendall(data)
                    except OSError:
                        s.alive = False
            idx += 1
            tick += 1
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.monotonic()
