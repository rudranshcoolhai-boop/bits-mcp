"""Does the work for the MCP server: one JSON request per line in, one answer per line out."""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

TOOLS = ("open", "find", "commit", "run", "look", "login")


def main() -> None:
    out = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)  # anything a recipe prints must not end up between the answers
    from .core import Core, Problem
    from .kinds.base import Stuck
    from .net import NetError

    core, writing = Core(), threading.Lock()

    def handle(ask: dict) -> None:
        try:
            if ask["tool"] not in TOOLS:
                raise Problem(f"No tool {ask['tool']!r}")
            ok, text = True, getattr(core, ask["tool"])(**ask["args"])
            core.keep()
        except (Problem, Stuck, NetError) as e:
            ok, text = False, str(e)
        except Exception:
            ok, text = False, "This is a bug in the tool itself (code is in bits/):\n" + "".join(traceback.format_exc().splitlines(True)[-14:])
        with writing:
            out.write(json.dumps({"id": ask["id"], "ok": ok, "text": text}) + "\n")

    with ThreadPoolExecutor(8) as pool:
        for line in sys.stdin:
            pool.submit(handle, json.loads(line))


if __name__ == "__main__":
    main()
