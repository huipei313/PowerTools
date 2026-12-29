"""VOFA+ 推流：JustFloat / FireWater，TCP 服务端或 UDP。"""

from __future__ import annotations

import asyncio
import ctypes
import math
import struct
import sys
import time
from collections.abc import Sequence

from ..errors import ConfigError, VirtualPlantError
from ..hub import SampleBlock
from ..plugins import resolve
from .base import ProtocolAdapter, to_float32

JUSTFLOAT_TAIL = b"\x00\x00\x80\x7f"


def encode_justfloat(values: Sequence[float]) -> bytes:
    # 帧尾与 float32 的 +Inf 同码，非有限值会被上位机误判为断帧，编码前必须清洗。
    return struct.pack(f"<{len(values)}f", *map(to_float32, values)) + JUSTFLOAT_TAIL


def encode_firewater(values: Sequence[float]) -> bytes:
    return ("vp:" + ",".join(f"{to_float32(v):.7g}" for v in values) + "\n").encode("ascii")


class VofaStream(ProtocolAdapter):
    OPTIONS = {"host": None, "port": 1347, "transport": "tcp", "frame": "justfloat", "max_rate_hz": 1000,
               "targets": [], "uplink": None}
    MAX_BACKLOG = 256 * 1024
    MAX_CLIENTS = 8
    UDP_PEER_TTL = 600.0

    def __init__(self, name, ctx, options):
        super().__init__(name, ctx, options)
        if self.opt["transport"] not in ("tcp", "udp"):
            raise ConfigError(f"协议 {name} 的 transport 只能是 tcp / udp")
        if not self.opt["max_rate_hz"] > 0:
            raise ConfigError(f"协议 {name} 的 max_rate_hz 必须大于 0")
        self.encode = resolve("frame", self.opt["frame"], ctx.base_dir)
        self.uplink = resolve("uplink", self.opt["uplink"], ctx.base_dir) if self.opt["uplink"] else None
        self.targets = [self._target(t) for t in self.opt["targets"]]
        self.clients: set[asyncio.StreamWriter] = set()
        self.peers: dict[tuple, tuple[float, object]] = {}
        self.server = self.udp = None
        self.dropped = 0
        self._phase = 0

    def _target(self, text: str) -> tuple[str, int]:
        host, sep, port = str(text).rpartition(":")
        if not sep or not port.isdigit():
            raise ConfigError(f"协议 {self.name} 的 targets 应为 主机:端口，实际为 {text!r}")
        return host, int(port)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        if self.opt["transport"] == "tcp":
            self.server = await asyncio.start_server(self._serve, self.host, self.opt["port"])
            self.port = self.server.sockets[0].getsockname()[1]
        else:
            self.udp, _ = await loop.create_datagram_endpoint(lambda: _UdpPeer(self),
                                                              local_addr=(self.host, self.opt["port"]))
            _ignore_port_unreachable(self.udp.get_extra_info("socket"))
            self.port = self.udp.get_extra_info("sockname")[1]
        self._unsubscribe = self.hub.subscribe(self._publish)

    async def stop(self) -> None:
        self._unsubscribe()
        if self.server:
            self.server.close()
            for writer in list(self.clients):
                writer.close()
        if self.udp:
            self.udp.close()

    def endpoint(self) -> str:
        return f"{self.opt['transport']}://{self.host}:{self.port}（{self.opt['frame']}）"

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if len(self.clients) >= self.MAX_CLIENTS:
            writer.close()
            return
        self.clients.add(writer)
        decoder = self.uplink() if self.uplink else None
        try:
            while data := await reader.read(4096):
                if decoder:
                    self.receive(decoder, data)
        except ConnectionError:
            pass
        finally:
            self.clients.discard(writer)
            writer.close()

    def receive(self, decoder, data: bytes) -> None:
        for name, value in decoder.feed(data):
            if not self.hub.link_ok(self.name):
                continue
            try:
                self.hub.set_params({name: value}, self.name)
            except VirtualPlantError as exc:
                self.hub.emit("error", f"{self.name} 调参被拒绝：{exc}")

    def _publish(self, block: SampleBlock) -> None:
        now = time.monotonic()
        for peer, (seen, _) in list(self.peers.items()):
            if now - seen > self.UDP_PEER_TTL:
                del self.peers[peer]
        if not (self.clients or self.targets or self.peers):
            return
        rate = self.hub.time_scale / block.dt
        every = max(1, math.ceil(rate / self.opt["max_rate_hz"]))
        frames = []
        for row in block.rows:
            if self._phase % every == 0 and self.hub.link_ok(self.name):
                frames.append(self.encode(row))
            self._phase += 1
        if not frames:
            return
        if self.udp:
            for addr in {*self.targets, *self.peers}:
                for frame in frames:
                    self.udp.sendto(frame, addr)
            return
        data = b"".join(frames)
        for writer in list(self.clients):
            # 慢客户端只丢自己的帧，不拖慢仿真与其他客户端。
            if writer.transport.get_write_buffer_size() > self.MAX_BACKLOG:
                self.dropped += len(frames)
            elif not writer.is_closing():
                writer.write(data)


def _ignore_port_unreachable(sock) -> None:
    """Windows：对端关闭端口后 recvfrom 会报 10054，使 asyncio 的接收循环永久停止，需在套接字上关闭该行为。"""
    if sys.platform != "win32":
        return
    sio_udp_connreset = 0x9800000C
    ws2 = ctypes.WinDLL("ws2_32")
    disable, returned = ctypes.c_ulong(0), ctypes.c_ulong(0)
    ws2.WSAIoctl.argtypes = [ctypes.c_size_t, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
                             ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    if ws2.WSAIoctl(sock.fileno(), sio_udp_connreset, ctypes.byref(disable), ctypes.sizeof(disable), None, 0,
                    ctypes.byref(returned), None, None):
        raise OSError(ws2.WSAGetLastError(), "WSAIoctl(SIO_UDP_CONNRESET) 失败")


class _UdpPeer(asyncio.DatagramProtocol):
    """收到任意数据报即登记对端，之后向其推流。"""

    def __init__(self, stream: VofaStream):
        self.stream = stream

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        s = self.stream
        if addr not in s.peers and len(s.peers) >= s.MAX_CLIENTS:
            # UDP 无法得知对端已离开，满员时让位给新对端。
            del s.peers[min(s.peers, key=lambda peer: s.peers[peer][0])]
        decoder = s.peers[addr][1] if addr in s.peers else (s.uplink() if s.uplink else None)
        s.peers[addr] = (time.monotonic(), decoder)
        if decoder:
            s.receive(decoder, data if data.endswith(b"\n") else data + b"\n")

    def error_received(self, exc: OSError) -> None:
        """单次收发错误不影响其他对端。"""
