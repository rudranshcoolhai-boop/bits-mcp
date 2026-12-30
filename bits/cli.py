"""The same tool from a terminal.

bits find [WORDS]                    pages and recipes
bits open PAGE... [--do STEP]...     open pages, take steps       (--grep X, --full)
bits do STEP...                      carry on with the last page  (--page p3)
bits commit BUTTON                   press a button that was held back
bits run [RECIPE] [name=value]...    run a recipe
bits look [forms|html|scripts|text|requests] [--grep X] [--page p3]
bits login [erp|swd]                 sign in
bits serve                           start the MCP server
"""
from __future__ import annotations

import argparse
import sys


def main() -> None:
    p = argparse.ArgumentParser(prog="bits", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["find", "open", "do", "commit", "run", "look", "login", "serve"])
    p.add_argument("words", nargs="*")
    p.add_argument("--do", action="append", default=[], metavar="STEP")
    p.add_argument("--page", default="")
    p.add_argument("--grep", default="")
    p.add_argument("--full", action="store_true")
    p.add_argument("--refresh", action="store_true")
    a = p.parse_args()
    if a.command == "serve":
        from .server import main as serve
        return serve()

    from .core import Core, Problem
    from .kinds.base import Stuck
    from .net import NetError

    core, words = Core(), a.words
    try:
        if a.command == "find":
            out = core.find(" ".join(words), refresh=a.refresh)
        elif a.command == "open":
            out = core.open(words if len(words) > 1 else "".join(words), a.do, a.grep, a.full)
        elif a.command == "do":
            out = core.open(a.page, words + a.do, a.grep, a.full)
        elif a.command == "commit":
            out = core.commit(" ".join(words), a.page)
        elif a.command == "run":
            out = core.run(words[0] if words else "", dict(w.split("=", 1) for w in words[1:]))
        elif a.command == "look":
            out = core.look(words[0] if words else "forms", a.page, a.grep)
        else:
            out = core.login(words[0] if words else "", wait=600)
        core.keep()
        print(out)
    except (Problem, Stuck, NetError) as e:
        core.keep()
        sys.exit(str(e))


if __name__ == "__main__":
    main()
