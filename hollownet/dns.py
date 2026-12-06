"""DNS responder. Every name resolves inside the simulation.

Single mode: every name answers with one address (the service itself).
Plan mode: each site gets a stable address from the pools in an address
plan, so wire traffic shows many destinations. The service host then needs
a local route for those pools, see docs/design.md.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
import socketserver
import struct
import threading
import time
from pathlib import Path

from .pki import site_of

TYPE_A, TYPE_AAAA, CLASS_IN = 1, 28, 1
TTL = 300


class Resolver:
    def __init__(self, answer_ip: str, plan: Path | None = None, seed: str = "hollownet",
                 control_dns: Path | None = None):
        self.answer = ipaddress.ip_address(answer_ip)
        self.seed = seed
        self.pools: list[ipaddress.IPv4Network] = []
        self.pinned: dict[str, ipaddress.IPv4Address] = {}
        if plan:
            data = json.loads(Path(plan).read_text())
            self.pools = [ipaddress.ip_network(p) for p in data.get("pools", [])]
            self.pinned = {k.lower(): ipaddress.ip_address(v) for k, v in data.get("hosts", {}).items()}
        # Records set at runtime from the control panel, reread from disk on change.
        self.control_dns = Path(control_dns) if control_dns else None
        self._control: dict[str, ipaddress.IPv4Address] = {}
        self._control_stamp = None
        self._control_checked = 0.0

    # Windows NCSI checks this exact answer; a different one triggers the probe to fail.
    CONNECTIVITY_PINS = {"dns.msftncsi.com": ipaddress.ip_address("131.107.255.255")}

    def _control_pins(self) -> dict:
        if not self.control_dns:
            return {}
        now = time.monotonic()
        if now - self._control_checked < 3:
            return self._control
        self._control_checked = now
        try:
            stamp = self.control_dns.stat().st_mtime_ns
        except OSError:
            self._control, self._control_stamp = {}, None
            return self._control
        if stamp == self._control_stamp:
            return self._control
        self._control_stamp = stamp
        try:
            raw = json.loads(self.control_dns.read_text())
            self._control = {k.lower(): ipaddress.ip_address(v) for k, v in raw.items()}
        except (OSError, ValueError):
            self._control = {}
        return self._control

    def address(self, name: str):
        name = name.strip(".").lower()
        control = self._control_pins()
        if name in control:
            return control[name]
        if name in self.pinned:
            return self.pinned[name]
        if name in self.CONNECTIVITY_PINS:
            return self.CONNECTIVITY_PINS[name]
        if not self.pools:
            return self.answer
        site = site_of(name)
        digest = int.from_bytes(hashlib.sha256(f"{self.seed}|{site}".encode()).digest()[:8], "big")
        pool = self.pools[digest % len(self.pools)]
        usable = max(pool.num_addresses - 2, 1)
        return pool.network_address + 1 + (digest // len(self.pools)) % usable


def _read_name(data: bytes, offset: int) -> tuple[str, int]:
    labels = []
    while True:
        length = data[offset]
        if length == 0:
            return ".".join(labels), offset + 1
        if length & 0xC0:
            raise ValueError("compressed name in question")
        labels.append(data[offset + 1: offset + 1 + length].decode("ascii", "replace"))
        offset += 1 + length


def answer(resolver: Resolver, query: bytes) -> bytes | None:
    """Build a response for one query packet. Returns None for junk."""
    if len(query) < 12:
        return None
    ident, flags, qdcount = struct.unpack("!HHH", query[:6])
    if flags & 0x8000 or qdcount != 1:
        return None
    try:
        name, end = _read_name(query, 12)
        qtype, qclass = struct.unpack("!HH", query[end: end + 4])
    except (ValueError, IndexError, struct.error):
        return struct.pack("!HHHHHH", ident, 0x8181, 0, 0, 0, 0)  # FORMERR
    question = query[12: end + 4]
    records = b""
    count = 0
    if qclass == CLASS_IN and qtype == TYPE_A:
        address = resolver.address(name)
        if address.version == 4:
            records = b"\xc0\x0c" + struct.pack("!HHIH", TYPE_A, CLASS_IN, TTL, 4) + address.packed
            count = 1
    # Every other type gets an empty NOERROR answer: the name exists, the type has no data.
    header = struct.pack("!HHHHHH", ident, 0x8480 | (flags & 0x0100), 1, count, 0, 0)
    return header + question + records


class _Udp(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        reply = answer(self.server.resolver, data)
        if reply:
            sock.sendto(reply, self.client_address)


class _Tcp(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            size = struct.unpack("!H", self.request.recv(2))[0]
            reply = answer(self.server.resolver, self.request.recv(size))
            if reply:
                self.request.sendall(struct.pack("!H", len(reply)) + reply)
        except (OSError, struct.error):
            pass


class DnsServer:
    def __init__(self, resolver: Resolver, bind: str = "0.0.0.0", port: int = 53):
        socketserver.ThreadingUDPServer.allow_reuse_address = True
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self.udp = socketserver.ThreadingUDPServer((bind, port), _Udp)
        self.port = self.udp.server_address[1]
        self.tcp = socketserver.ThreadingTCPServer((bind, self.port), _Tcp)
        for server in (self.udp, self.tcp):
            server.resolver = resolver
            server.daemon_threads = True

    def start(self) -> None:
        for server in (self.udp, self.tcp):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        for server in (self.udp, self.tcp):
            server.shutdown()
            server.server_close()


def query(server: str, port: int, name: str, qtype: int = TYPE_A, timeout: float = 3.0) -> list[str]:
    """Tiny client for tests and health checks. Returns A record addresses."""
    packet = struct.pack("!HHHHHH", 0x4242, 0x0100, 1, 0, 0, 0)
    packet += b"".join(bytes([len(label)]) + label.encode() for label in name.strip(".").split(".")) + b"\x00"
    packet += struct.pack("!HH", qtype, CLASS_IN)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(packet, (server, port))
        data = sock.recv(512)
    count = struct.unpack("!H", data[6:8])[0]
    offset = len(packet)
    found = []
    for _ in range(count):
        rtype, _cls, _ttl, size = struct.unpack("!HHIH", data[offset + 2: offset + 12])
        if rtype == TYPE_A:
            found.append(socket.inet_ntoa(data[offset + 12: offset + 12 + size]))
        offset += 12 + size
    return found
