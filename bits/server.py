"""The MCP server. A thin front that stays up while the code behind it changes:
all work happens in a worker process, restarted when a file in bits/ or sites/
is newer than it. Recipes need no restart, they are read on every call."""
from __future__ import annotations

import asyncio
import json
import sys

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .paths import RUNTIME, STATE
from .session import load
from .sites import ROOT, load_sites


def instructions() -> str:
    text = """BITS Pilani's ERP (grades, attendance, registration, fees) and SWD (hostel, mess, leave, certificates) as plain text. Use these tools instead of a browser or screenshots.

open(page, do=[...]) loads a page by name and takes steps in the same call. In its answer [X] is something to click, {F: v} is a field, * marks the current choice. Type names back exactly as printed.
Independent pages: open(["A", "B"]) loads them together.
Unsure of a name: find(). A page the site added recently is found the same way.
Anything that submits, saves, enrols or drops is held back until commit(). Ask the user first, every time.
Not signed in: login() opens a window where the user signs in. Never ask for a password.
A job that will come up again deserves a recipe: see DEVELOPING.md in """ + str(ROOT)
    for name in load_sites():
        pages = [p for p in load(STATE / "maps" / f"{name}.json", {}).get("pages", []) if p["path"][0] != "Menu"]
        names = ", ".join(dict.fromkeys(p["path"][-1] for p in pages))
        if names:
            text += f"\n{name} pages: {names}"
    return text if len(text) < 2040 else text[:2000].rsplit(",", 1)[0] + " ... (find lists the rest)"  # longer ones get cut off


LOG = RUNTIME / "worker.log"


class Worker:
    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None
        self.waiting: dict[int, asyncio.Future] = {}
        self.version, self.count = 0.0, 0
        self.starting = asyncio.Lock()

    @staticmethod
    def code_version() -> float:
        return max(p.stat().st_mtime for folder, what in (("bits", "*.py"), ("sites", "*.toml")) for p in (ROOT / folder).rglob(what))

    async def _ready(self) -> asyncio.subprocess.Process:
        async with self.starting:
            alive = self.proc is not None and self.proc.returncode is None
            if alive and (self.waiting or self.code_version() <= self.version):
                return self.proc
            if alive:
                self.proc.terminate()
                await self.proc.wait()
            self.version = self.code_version()
            RUNTIME.mkdir(parents=True, exist_ok=True, mode=0o700)
            with LOG.open("wb") as log:
                self.proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "bits.worker", cwd=ROOT, limit=64 * 1024 * 1024,
                                                                 stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=log)
            asyncio.create_task(self._listen(self.proc))
            return self.proc

    async def _listen(self, proc: asyncio.subprocess.Process) -> None:
        async for line in proc.stdout:
            answer = json.loads(line)
            if (future := self.waiting.pop(answer["id"], None)) and not future.done():
                future.set_result(answer)
        await proc.wait()
        if proc is self.proc:  # it died: do not leave anyone waiting
            for future in self.waiting.values():
                if not future.done():
                    said = LOG.read_text(errors="replace").strip()[-1500:]
                    future.set_result({"ok": False, "text": f"The code in bits/ stopped with an error (exit {proc.returncode}). Fix it and call again, no restart needed.\n{said}"})
            self.waiting.clear()

    async def ask(self, tool: str, **args) -> str:
        proc = await self._ready()
        self.count += 1
        ident, future = self.count, asyncio.get_running_loop().create_future()
        self.waiting[ident] = future
        try:
            proc.stdin.write((json.dumps({"id": ident, "tool": tool, "args": args}) + "\n").encode())
            await proc.stdin.drain()
        except ConnectionError:
            pass  # it just stopped; _listen answers with the reason
        answer = await future
        if not answer["ok"]:
            raise ToolError(answer["text"])
        return answer["text"]


worker = Worker()
server = MCPServer("bits", title="BITS ERP and SWD", instructions=instructions(), log_level="WARNING")


def tool(title: str, *, reads: bool = False, changes: bool = False):
    return server.tool(annotations=ToolAnnotations(title=title, read_only_hint=reads, destructive_hint=changes, open_world_hint=True), structured_output=False)


@tool("Open or use a page")
async def open(page: str | list[str] = "", do: list[str] = [], grep: str = "", full: bool = False) -> str:
    """Open a page of the ERP or SWD and, in the same call, use it. Returns the page as text.

    page: a name ("View Grades", "swd:Leave"), a path or address, the id of an open page ("p3"), or a list of names to load together. Leave out to carry on with the last page.
    do: steps in order. "click Weekly Schedule", "set Term = First Semester", "tick I agree", "untick X". When a name repeats, use the number shown ("click View#2") or text from its line ("click View @ CS F111").
    grep: only return lines matching this pattern (tables keep their header).
    full: return everything, even if long.
    After steps on the same page only the changes are returned."""
    return await worker.ask("open", page=page, do=do, grep=grep, full=full)


@tool("Find a page", reads=True)
async def find(query: str = "", site: str = "", refresh: bool = False) -> str:
    """List pages and recipes, or search them. The site's own menus are read, so new pages turn up by themselves (marked NEW). site: "erp" or "swd". refresh: read the menus again now."""
    return await worker.ask("find", query=query, site=site, refresh=refresh)


@tool("Press a button that changes something", changes=True)
async def commit(press: str, page: str = "") -> str:
    """Press one button that `open` or `run` held back because it submits, saves, enrols, drops or deletes. Only after telling the user what it will do and getting a clear yes. press: the button's name as given. page: the page id as given."""
    return await worker.ask("commit", press=press, page=page)


@tool("Run a recipe")
async def run(recipe: str = "", args: dict = {}) -> str:
    """Run a saved shortcut, such as every grade in one call. Without a name, list them. Recipes are small Python files in recipes/; write a new one for any job that will come up again."""
    return await worker.ask("run", recipe=recipe, args=args)


@tool("Look at a page's code", reads=True)
async def look(what: str = "forms", page: str = "", grep: str = "") -> str:
    """What is underneath an open page, for writing recipes or when `open` leaves something out. what: "forms" (every field and button with what it sends), "html", "scripts", "text" or "requests" (recent traffic with timings). grep: only matching lines."""
    return await worker.ask("look", what=what, page=page, grep=grep)


@tool("Sign in")
async def login(site: str = "") -> str:
    """Check sign-in and, if needed, open a Firefox window where the user signs in themselves. ERP usually renews without a window. Waits up to 45 seconds; call again if the user needs longer. site: "erp", "swd" or empty for both."""
    return await worker.ask("login", site=site)


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
