"""HTTP that finds its own way to the campus sites.

Campus DNS gives swd.bits-pilani.ac.in a private 172.18.x.x address. On a laptop
running Docker that range belongs to docker0, so a normal connection goes
nowhere. `dial` tries the normal route, then the same address through the real
network card, then the public address, and remembers whichever answered.
"""
from __future__ import annotations

import errno
import os
import select
import socket
import struct
import threading
import time
from urllib.parse import urljoin, urlsplit

import httpcore2
import httpx2
from httpcore2._backends.sync import SyncStream

VIRTUAL = ("lo", "docker", "br-", "veth", "virbr", "vmnet", "tailscale", "tun", "wg", "CloudflareWARP")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0 bits-mcp/0.1"

_winner: dict[str, tuple[str, str | None]] = {}  # host -> (address, network card or None)


class NetError(Exception):
    """A site could not be reached. The message is written for the person using the tool."""


# ---------------------------------------------------------------- finding a route

def real_cards() -> list[str]:
    """Physical network cards that hold a default route, best first (Linux only)."""
    try:
        lines = open("/proc/net/route").read().splitlines()[1:]
    except OSError:
        return []
    rows = [line.split() for line in lines]
    return [r[0] for r in sorted(rows, key=lambda r: int(r[6])) if r[1] == "00000000" and not r[0].startswith(VIRTUAL)]


def public_dns(host: str) -> list[str]:
    """Look a name up on public DNS, skipping the campus resolver."""
    labels = b"".join(bytes([len(p)]) + p.encode() for p in host.split("."))
    query = struct.pack(">HHHHHH", int.from_bytes(os.urandom(2)), 0x100, 1, 0, 0, 0) + labels + b"\0" + struct.pack(">HH", 1, 1)
    for server in ("1.1.1.1", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(2)
                s.sendto(query, (server, 53))
                reply = s.recv(2048)
        except OSError:
            continue
        found, at = [], len(query)
        for _ in range(struct.unpack(">H", reply[6:8])[0]):
            while reply[at] and reply[at] < 192:  # a name: labels, or a pointer
                at += reply[at] + 1
            at += 2 if reply[at] >= 192 else 1
            kind, _, _, size = struct.unpack(">HHIH", reply[at : at + 10])
            at += 10
            if kind == 1:
                found.append(socket.inet_ntoa(reply[at : at + 4]))
            at += size
        if found:
            return found
    return []


def routes(host: str, port: int):
    """Yield (address, card) pairs to try, cheapest guess first. Lazy, so the
    public lookup only happens when the campus answers did not connect."""
    if host in _winner:
        yield _winner[host]
    try:
        known = [i[4][0] for i in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)]
    except OSError:
        known = []
    for ip in known:
        yield ip, None
    for ip in known:
        for card in real_cards():
            yield ip, card
    for ip in public_dns(host):
        if ip not in known:
            yield ip, None


def dial(host: str, port: int = 443, timeout: float = 15.0) -> socket.socket:
    """Open a TCP connection, starting a new attempt every 0.25 s until one answers."""
    deadline = time.monotonic() + timeout
    attempts, seen, errors = routes(host, port), set(), []
    waiting: dict[socket.socket, tuple[str, str | None]] = {}
    next_start, more = 0.0, True
    try:
        while time.monotonic() < deadline:
            if more and (not waiting or time.monotonic() >= next_start):
                route = next(attempts, None)
                if route is None:
                    more = False
                elif route not in seen:
                    seen.add(route)
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sock.setblocking(False)
                    try:
                        if route[1]:
                            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, route[1].encode())
                        code = sock.connect_ex((route[0], port))
                    except OSError as e:
                        code = e.errno or errno.EIO
                    if code in (0, errno.EINPROGRESS):
                        waiting[sock] = route
                        next_start = time.monotonic() + 0.25
                    else:
                        errors.append(f"{route[0]}: {os.strerror(code)}")
                        sock.close()
                continue
            if not waiting:
                break
            until = min(deadline, next_start) if more else deadline
            _, ready, _ = select.select([], list(waiting), [], max(0.0, until - time.monotonic()))
            for sock in ready:
                route = waiting.pop(sock)
                code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if code == 0:
                    _winner[host] = route
                    sock.setblocking(True)
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    return sock
                errors.append(f"{route[0]}: {os.strerror(code)}")
                sock.close()
                _winner.pop(host, None) if _winner.get(host) == route else None
    finally:
        for sock in waiting:
            sock.close()
    raise NetError(f"{host} did not answer ({'; '.join(dict.fromkeys(errors)) or 'timed out'}). Is this laptop online?")


class _Backend(httpcore2.NetworkBackend):
    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        return SyncStream(dial(host, port, timeout or 15.0))

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


# ---------------------------------------------------------------- talking to a site

class Http:
    """A small client for one site. It keeps connections warm, follows redirects
    only inside the site, and refuses every other host, so nothing a page says
    can make it send the session somewhere else."""

    def __init__(self, hosts: list[str], cookies: list[dict] = ()):
        self.hosts = set(hosts)
        # HTTP/1.1 on purpose: the ERP's front server ends shared HTTP/2 connections
        # mid-request. Idle connections are dropped before the server would do it.
        transport = httpx2.HTTPTransport()
        transport._pool = httpcore2.ConnectionPool(
            ssl_context=httpx2.create_ssl_context(), max_connections=6,
            keepalive_expiry=45, network_backend=_Backend(),
        )
        self.client = httpx2.Client(transport=transport, timeout=httpx2.Timeout(60, connect=15), headers={
            "User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.7"})
        self.log: list[dict] = []
        self._gate = threading.Semaphore(5)  # be gentle: at most 5 requests at once
        self.set_cookies(cookies)

    def set_cookies(self, cookies: list[dict]) -> None:
        self.client.cookies.clear()
        for c in cookies:
            self.client.cookies.set(c["name"], c["value"], domain=c["domain"], path=c.get("path", "/"))

    def get_cookies(self) -> list[dict]:
        return [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path} for c in self.client.cookies.jar]

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.hostname in self.hosts

    def _send(self, method: str, url: str, kw: dict) -> httpx2.Response:
        """One request. Reads are tried again if the connection drops. Forms never
        are: nobody can tell whether the first one arrived."""
        host = urlsplit(url).hostname
        for left in (2, 1, 0) if method == "GET" else (0,):
            try:
                return self.client.request(method, url, follow_redirects=False, **kw)
            except httpx2.TimeoutException:
                sent = "" if method == "GET" else " The form may still have gone through: open the page again and check before repeating it."
                raise NetError(f"{host} took longer than 60 s to answer.{sent}") from None
            except httpx2.TransportError as e:
                if left and not isinstance(e.__cause__, NetError):
                    time.sleep(0.3)
                    continue
                sent = "" if method == "GET" or isinstance(e, httpx2.ConnectError) else " The form may or may not have arrived: open the page again and check before repeating it."
                raise NetError(f"Connection to {host} failed: {e}.{sent}") from None

    def request(self, method: str, url: str, **kw) -> httpx2.Response:
        """Send a request. A redirect that leaves the site is returned, not followed."""
        for _ in range(10):
            if url.startswith("http://") and urlsplit(url).hostname in self.hosts:
                url = "https://" + url[7:]
            if not self.allowed(url):
                raise NetError(f"Refused: {url.split('?')[0][:120]} is not on this site. Allowed: {', '.join(sorted(self.hosts))}")
            with self._gate:
                start = time.monotonic()
                r = self._send(method, url, kw)
            self.log.append({"method": method, "url": url, "status": r.status_code, "ms": round(1000 * (time.monotonic() - start)),
                             "kb": round(len(r.content) / 1024, 1), "type": r.headers.get("content-type", "")})
            del self.log[:-60]
            if r.status_code not in (301, 302, 303, 307, 308) or "location" not in r.headers:
                return r
            target = urljoin(url, r.headers["location"])
            if urlsplit(target).hostname not in self.hosts:
                return r  # e.g. off to Google to sign in: the caller decides
            url = target
            if r.status_code in (301, 302, 303) and method != "HEAD":
                method, kw = "GET", {k: v for k, v in kw.items() if k == "headers"}
        raise NetError(f"Too many redirects at {url.split('?')[0]}")
