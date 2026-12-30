"""Signing in, without ever touching a password.

The user signs in inside an ordinary Firefox window that has its own profile
(separate from their everyday Firefox). Firefox keeps the state of open windows
in a file in that profile, and this module reads the session cookies of the BITS
sites from there. Cookies of any other site, Google included, are skipped.

Because Google stays signed in inside that profile, a site that uses Google
sign-in can renew its session by opening the same profile without a window.
"""
from __future__ import annotations

import json
import os
import select
import shutil
import signal
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .net import NetError, dial
from .paths import STATE

PROFILE = STATE / "firefox"

PREFS = {
    "browser.sessionstore.interval": 1000,  # write window state (with session cookies) every second
    "browser.sessionstore.privacy_level": 0,
    "browser.sessionstore.resume_from_crash": False,
    "browser.shell.checkDefaultBrowser": False,
    "browser.aboutwelcome.enabled": False,
    "browser.startup.page": 0,
    "browser.tabs.warnOnClose": False,
    "startup.homepage_welcome_url": "",
    "browser.startup.homepage_override.mstone": "ignore",
    "datareporting.policy.dataSubmissionEnabled": False,
}


def save_private(path: Path, data) -> None:
    """Write JSON that only this user can read, replacing the old file in one step."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")  # created readable by this user only
    with os.fdopen(handle, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def gui_env() -> dict[str, str]:
    """An environment a window can open in. MCP clients start servers with almost
    no environment, so the display settings are taken from the user's login session."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={env['XDG_RUNTIME_DIR']}/bus")
    if not (env.get("WAYLAND_DISPLAY") or env.get("DISPLAY")):
        try:
            out = subprocess.run(["systemctl", "--user", "show-environment"], env=env, capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        for line in out.splitlines():
            key, _, value = line.partition("=")
            if key in ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP"):
                env[key] = value
    return env


# ---------------------------------------------------------------- a route for the window

class Tunnel:
    """A local HTTPS proxy that lets the sign-in window use the same route as the
    tool. It passes encrypted bytes through unread, and only to the given hosts."""

    def __init__(self, hosts: list[str]):
        self.hosts = set(hosts)
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client: socket.socket) -> None:
        with client:
            try:
                client.settimeout(20)
                head = b""
                while b"\r\n\r\n" not in head and len(head) < 65536:
                    chunk = client.recv(4096)
                    if not chunk:
                        return
                    head += chunk
                method, target, _ = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ", 2)
                if method != "CONNECT":  # plain http:// link: send the browser to https
                    host = target.removeprefix("http://")
                    where = f"https://{host}" if host.split("/")[0] in self.hosts else "about:blank"
                    client.sendall(f"HTTP/1.1 307 Use HTTPS\r\nLocation: {where}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
                    return
                host, _, port = target.rpartition(":")
                if host not in self.hosts or port != "443":
                    client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                    return
                with dial(host) as upstream:
                    client.sendall(b"HTTP/1.1 200 Connected\r\n\r\n")
                    self._pump(client, upstream)
            except (OSError, ValueError, NetError):
                return

    @staticmethod
    def _pump(a: socket.socket, b: socket.socket) -> None:
        a.settimeout(None), b.settimeout(None)
        while True:
            ready, _, _ = select.select([a, b], [], [], 300)
            if not ready:
                return
            for src in ready:
                data = src.recv(65536)
                if not data:
                    return
                (b if src is a else a).sendall(data)


# ---------------------------------------------------------------- reading the profile

def unpack_mozlz4(raw: bytes) -> bytes:
    """Firefox stores window state as LZ4 behind an 8-byte marker and a length."""
    if raw[:8] != b"mozLz40\0":
        raise ValueError("not a Firefox session file")
    src, out, i = memoryview(raw)[12:], bytearray(), 0

    def length(n: int) -> int:
        nonlocal i
        if n == 15:
            while True:
                n += src[i]
                i += 1
                if src[i - 1] != 255:
                    break
        return n

    while i < len(src):
        token = src[i]
        i += 1
        n = length(token >> 4)
        out += src[i : i + n]
        i += n
        if i >= len(src):
            break
        offset = src[i] | src[i + 1] << 8
        i += 2
        n = length(token & 15) + 4
        chunk = out[len(out) - offset : len(out) - offset + n]
        out += (chunk * (n // len(chunk) + 1))[:n]
    return bytes(out)


def _matches(host: str, domains: list[str]) -> bool:
    host = host.lstrip(".")
    return any(host == d or host.endswith("." + d) for d in domains)


class Browser:
    """The sign-in window and its profile."""

    def __init__(self):
        self.tunnel: Tunnel | None = None

    def _window_state(self) -> dict:
        for name in ("recovery.jsonlz4", "recovery.baklz4"):
            try:
                return json.loads(unpack_mozlz4((PROFILE / "sessionstore-backups" / name).read_bytes()))
            except (OSError, ValueError, IndexError):
                continue
        return {}

    def cookies(self, domains: list[str]) -> list[dict]:
        """Cookies of these domains only. Nothing else is kept in memory or returned."""
        found = {}
        if (PROFILE / "cookies.sqlite").exists():  # cookies with an expiry date
            with tempfile.TemporaryDirectory() as tmp:
                for f in PROFILE.glob("cookies.sqlite*"):
                    shutil.copy(f, tmp)
                db = sqlite3.connect(Path(tmp) / "cookies.sqlite")
                try:
                    for d in domains:
                        rows = db.execute("SELECT host, name, value, path FROM moz_cookies WHERE (host = ? OR host LIKE ?)", (d, f"%.{d}"))
                        for host, name, value, path in rows:
                            found[host, name, path] = value
                except sqlite3.Error:
                    pass
                finally:
                    db.close()
        for c in self._window_state().get("cookies", []):  # cookies that last until the browser closes
            if _matches(c.get("host", ""), domains):
                found[c["host"], c["name"], c.get("path", "/")] = c.get("value", "")
        return [{"domain": h, "name": n, "path": p, "value": v} for (h, n, p), v in found.items()]

    def tabs(self) -> list[str]:
        """Addresses currently open in the sign-in window."""
        urls = []
        for w in self._window_state().get("windows", []):
            for t in w.get("tabs", []):
                if t.get("entries"):
                    urls.append(t["entries"][min(t.get("index", 1), len(t["entries"])) - 1].get("url", ""))
        return urls

    # -- the window itself

    def pid(self) -> int | None:
        """Process id of the Firefox using our profile, if one is running."""
        try:
            pid = int(os.readlink(PROFILE / "lock").rpartition("+")[2])
            running = str(PROFILE).encode() in Path(f"/proc/{pid}/cmdline").read_bytes()
        except (OSError, ValueError):
            return None
        return pid if running else None

    def open(self, urls: list[str], hosts: list[str], headless: bool = False) -> None:
        firefox = shutil.which("firefox")
        if not firefox:
            raise NetError("Firefox is needed for the sign-in window and was not found.")
        self.close()
        PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
        for old in PROFILE.glob("sessionstore*"):  # start clean, so an old session is never mistaken for a new one
            shutil.rmtree(old) if old.is_dir() else old.unlink()
        self.tunnel = self.tunnel or Tunnel(hosts)
        self.tunnel.hosts |= set(hosts)
        rule = " || ".join(f"h=='{h}'" for h in sorted(self.tunnel.hosts))
        pac = f"function FindProxyForURL(u,h){{return ({rule})?'PROXY 127.0.0.1:{self.tunnel.port}':'DIRECT'}}"
        prefs = PREFS | {"network.proxy.type": 2, "network.proxy.autoconfig_url": f"data:text/javascript,{pac}"}
        (PROFILE / "user.js").write_text("".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in prefs.items()))
        cmd = [firefox, "--no-remote", "--profile", str(PROFILE), "--name", "bits-signin", "--class", "bits-signin"]
        started = subprocess.Popen(cmd + (["--headless"] if headless else []) + urls, env=gui_env(), start_new_session=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):  # it needs a moment before it claims the profile
            if self.pid():
                return
            if started.poll() is not None:
                raise NetError(f"Firefox did not start (exit {started.returncode}). Is there a screen to show it on?")
            time.sleep(0.1)
        started.terminate()
        raise NetError("Firefox did not start within 10 seconds.")

    def farewell(self, names: list[str], seconds: float = 4) -> None:
        """Say that sign-in worked before closing, so it does not look like a crash."""
        if tell := shutil.which("notify-send"):
            subprocess.run([tell, "--app-name=BITS sign-in", f"Signed in to {' and '.join(n.upper() for n in names)}",
                            "That worked. The sign-in window closes by itself now."], env=gui_env(), check=False, timeout=5)
        time.sleep(seconds)
        self.close()

    def close(self) -> None:
        """Close the sign-in window. Only ever touches a Firefox started with our profile."""
        pid = self.pid()
        if not pid:
            return
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(50):
                if not self.pid():
                    return
                time.sleep(0.1)
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
