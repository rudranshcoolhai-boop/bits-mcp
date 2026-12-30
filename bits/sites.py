"""Site definitions. Adding a website is one .toml file in sites/."""
from __future__ import annotations

import tomllib
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent.parent


class SiteConfig:
    def __init__(self, path: Path):
        self.raw = tomllib.loads(path.read_text())
        self.name: str = self.raw["name"]
        self.title: str = self.raw.get("title", self.name)
        self.kind: str = self.raw.get("kind", "forms")
        self.base: str = self.raw["base"].rstrip("/")
        self.hosts: list[str] = self.raw["hosts"]
        self.cookie_domain: str = self.raw.get("cookie_domain", self.hosts[0])
        self.login_url: str = urljoin(self.base + "/", self.raw.get("login", "/"))
        self.silent_login: bool = self.raw.get("silent_login", False)

    def section(self, name: str) -> dict:
        return self.raw.get(name, {})


def load_sites(folder: Path = ROOT / "sites") -> dict[str, SiteConfig]:
    return {s.name: s for s in (SiteConfig(p) for p in sorted(folder.glob("*.toml")))}
