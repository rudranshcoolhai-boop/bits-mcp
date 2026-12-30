"""Recipes: small named shortcuts, one file each in recipes/.

    from bits.recipe import recipe

    @recipe
    def dues(erp):
        "What I owe, by term."
        return erp.open("Account Inquiry").table("due")

The first parameters are site names; the rest are options the caller can pass.
Files are read again on every call, so an edit works straight away.
"""
from __future__ import annotations

import inspect
import runpy
from pathlib import Path

from .sites import ROOT

FOLDER = ROOT / "recipes"


def recipe(fn):
    fn.__recipe__ = True
    return fn


def load_recipes(folder: Path = FOLDER) -> tuple[dict, dict[str, str]]:
    """All recipes by name, and the files that failed to load with the reason."""
    good, bad = {}, {}
    for path in sorted(folder.glob("*.py")):
        try:
            for name, fn in runpy.run_path(str(path)).items():
                if getattr(fn, "__recipe__", False):
                    good[name] = fn
        except Exception as e:
            bad[path.name] = f"{type(e).__name__}: {e}"
    return good, bad


def describe(fn, sites) -> str:
    params = [p for n, p in inspect.signature(fn).parameters.items() if n not in sites]
    args = ", ".join(p.name if p.default is p.empty else f"{p.name}={p.default!r}" for p in params)
    return f"{fn.__name__}({args}): {(inspect.getdoc(fn) or '').splitlines()[0] if fn.__doc__ else 'no description'}"
