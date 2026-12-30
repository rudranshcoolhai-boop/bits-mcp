import os
import sys
import tempfile
from pathlib import Path

os.environ["BITS_STATE"] = tempfile.mkdtemp(prefix="bits-tests-")  # never touch the real sessions
sys.path.insert(0, str(Path(__file__).parent))

import httpx2
import pytest

from bits.core import Core
from fakes import FakeErp, FakeSwd


def connect(fakes) -> Core:
    """A fresh start of the tool, wired to the stand-in sites."""
    core = Core()
    core.fake = fakes
    for name, fake in fakes.items():
        core.sites[name].http.client = httpx2.Client(transport=httpx2.MockTransport(fake))
        core.sites[name].http.client.cookies.set("s", "1", domain=core.sites[name].cfg.hosts[0])
    core.sites["swd"].remember(home="https://swd.bits-pilani.ac.in/Student/StudentHome.aspx")
    return core


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The whole tool wired to the two stand-in sites."""
    for name in ("STATE", "RUNTIME"):
        for module in ("bits.core", "bits.kinds.base", "bits.paths"):
            monkeypatch.setattr(f"{module}.{name}", tmp_path)
    monkeypatch.setattr("bits.kinds.base.FILES", tmp_path / "files")
    return connect({"erp": FakeErp(), "swd": FakeSwd()})
