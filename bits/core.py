"""Everything the tool can do. The MCP server and the terminal command both call this."""
from __future__ import annotations

import difflib
import inspect
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import urlsplit

from .kinds.base import Live, NeedsCommit, SignedOut, Site, Stuck
from .kinds.peoplesoft import PeopleSoft
from .kinds.webforms import WebForms
from .net import NetError
from .page import Page, Table, norm
from .recipe import describe, load_recipes
from .paths import RUNTIME, STATE
from .session import Browser, load, save_private
from .sites import load_sites

KINDS = {k.kind: k for k in (Site, PeopleSoft, WebForms)}
MAX_OPEN = 6  # pages kept in use; the oldest makes room for a new one
LIMIT = 12000  # characters of page text returned unless more is asked for


class Problem(Exception):
    """Something the caller should read and act on. The message says what to do next."""


class SiteHandle:
    """What a recipe gets for a site: `erp.open("View Grades")`."""

    def __init__(self, core: "Core", site: Site):
        self._core, self.site = core, site

    def open(self, page: str) -> Live:
        named = page.startswith("http") or page.partition(":")[0] in self._core.sites
        return self._core.load(page if named else f"{self.site.name}:{page}")

    def open_all(self, *pages: str) -> list[Live]:
        """Several pages at the same time."""
        with ThreadPoolExecutor(5) as pool:
            return list(pool.map(self.open, pages))


class Core:
    def __init__(self):
        self.browser = Browser()
        self.sites: dict[str, Site] = {n: KINDS[c.kind](c) for n, c in load_sites().items()}
        self.maps: dict[str, dict] = {n: load(STATE / "maps" / f"{n}.json", {}) for n in self.sites}
        self.live: dict[str, Live] = {}
        self.current = ""  # the page `open` carries on with when none is named
        self.pending: NeedsCommit | None = None
        self._lock = threading.RLock()
        self._login_lock = threading.Lock()
        self._rereading: set[str] = set()
        self._news: list[str] = []  # pages that appeared since the menus were last read
        self._count = 0
        self._held: dict = {}  # a button held back by an earlier run, see _hold_again
        self._restore()

    # Open pages are kept between runs, so the code can reload (or the terminal
    # command exit) without losing the place.

    def _restore(self) -> None:
        kept = load(RUNTIME / "open.json", {})
        if time.time() - kept.get("at", 0) > 40 * 60:
            return
        self._count, self.current = kept.get("count", 0), kept.get("current", "")
        for k in kept.get("pages", []):
            if site := self.sites.get(k["site"]):
                live = Live(site, k["id"], k["window"])
                live.name, live.trail = k["name"], k["trail"]
                self.live[k["id"]] = live.show(Page(k["source"], k["url"], site.reader(offline=True)))
        self._held = kept.get("held") or {}

    def keep(self) -> None:
        """Remember the open pages. Called after every command."""
        with self._lock:
            pages = [{"id": l.id, "site": l.site.name, "window": l.window, "name": l.name, "trail": l.trail, "url": l.page.url, "source": l.page.as_it_stands()}
                     for l in self.live.values() if l.page]
            n = self.pending
            held = {"page": n.live.id, "names": [n.action.name, n.action.label]} if n and n.still_stands() else self._held
            save_private(RUNTIME / "open.json", {"at": time.time(), "count": self._count, "current": self.current, "pages": pages, "held": held})

    def site(self, name: str) -> Site:
        if name not in self.sites:
            raise Problem(f"No site called {name!r}. Known sites: {', '.join(self.sites)}")
        return self.sites[name]

    # ------------------------------------------------------------ signing in

    def _renew(self, site: Site, timeout: float = 25) -> bool:
        """Renew a Google sign-in session without a window, if Google still knows the user."""
        if self.browser.pid() or not site.memory.get("signed_in_before"):
            return False
        self.browser.open([site.cfg.login_url], site.cfg.hosts, headless=True)
        try:
            return self._wait_for([site], timeout) == []
        finally:
            self.browser.close()

    def _wait_for(self, sites: list[Site], timeout: float) -> list[Site]:
        """Watch the sign-in window until every site works. Returns the ones that do not yet."""
        left, tried, end = list(sites), {}, time.monotonic() + timeout
        while left and time.monotonic() < end:
            time.sleep(1)
            tabs = self.browser.tabs()
            for site in list(left):
                cookies = self.browser.cookies([site.cfg.cookie_domain])
                look = (sorted((c["name"], c["value"]) for c in cookies), tabs)
                if tried.get(site.name) == look:
                    continue  # nothing new since the last look
                tried[site.name] = look
                if site.adopt(cookies, tabs):
                    site.remember(signed_in_before=True)
                    left.remove(site)
            if not self.browser.pid():
                break
        return left

    def login(self, site: str = "", wait: float = 45) -> str:
        """Sign in to one site, or to all of them. The user types; this only watches."""
        wanted = [self.site(site)] if site else list(self.sites.values())
        with self._login_lock:
            done, todo = [], []
            for s in wanted:
                (done if s.signed_in() or (s.cfg.silent_login and self._renew(s)) else todo).append(s)
            if todo:
                if not self.browser.pid():
                    self.browser.open([s.cfg.login_url for s in todo], [h for s in todo for h in s.cfg.hosts])
                    time.sleep(2)
                left = self._wait_for(todo, wait)
                done += [s for s in todo if s not in left]
                if left:
                    names = " and ".join(s.name for s in left)
                    state = "is open and waiting" if self.browser.pid() else "was closed"
                    ok = f"Signed in: {', '.join(s.name for s in done)}. " if done else ""
                    return f"{ok}Not signed in yet: {names}. The Firefox sign-in window {state}. Ask the user to sign in there, then call login again."
                self.browser.farewell([s.name for s in todo])
        return f"Signed in: {', '.join(s.name for s in done)}."

    def _with_session(self, site: Site, do):
        """Run something, renewing the session once if it turns out to be gone."""
        try:
            result = do()
        except SignedOut:
            with self._login_lock:
                back = site.signed_in() or (site.cfg.silent_login and self._renew(site))
            if not back:
                raise Problem(f"Not signed in to {site.name}. Call login('{site.name}'): a Firefox window opens for the user to sign in.") from None
            try:
                result = do()
            except SignedOut:
                raise Problem(f"{site.name} keeps signing out. Call login('{site.name}').") from None
        site.save_session()
        return result

    # ------------------------------------------------------------ the map

    def _reread_daily(self, site: Site) -> None:
        """Once a day, read the menus again in the background, so pages the site
        added are noticed without anyone asking."""
        kept = self.maps[site.name]
        if site.name in self._rereading or not kept.get("pages") or time.time() - kept.get("read", 0) < 20 * 3600:
            return
        self._rereading.add(site.name)

        def work():
            try:
                self.map(site, fresh=True)
            except (Problem, NetError, Stuck):
                pass  # not signed in, or offline: try again another time
            finally:
                self._rereading.discard(site.name)

        threading.Thread(target=work, daemon=True).start()

    def map(self, site: Site, fresh: bool = False) -> list[dict]:
        """Pages of a site, crawled from its own menus and kept on disk."""
        kept = self.maps[site.name]
        if fresh or not kept.get("pages"):
            known = {tuple(p["path"]): p for p in kept.get("pages", [])}
            pages = self._with_session(site, site.crawl)
            today, seen = date.today().isoformat(), {}
            for p in pages:  # two different pages can have the same name
                n = seen[tuple(p["path"])] = seen.get(tuple(p["path"]), 0) + 1
                if n > 1:
                    p["path"] = [*p["path"][:-1], f"{p['path'][-1]} ({n})"]
                p["since"] = known.get(tuple(p["path"]), {}).get("since", today if known else "")
            self._news += [f"{site.name}:{' > '.join(p['path'])}" for p in pages if known and tuple(p["path"]) not in known]
            kept = self.maps[site.name] = {"pages": pages, "read": time.time()}
            save_private(STATE / "maps" / f"{site.name}.json", kept)
        return kept["pages"]

    def _search(self, query: str, pages: list[tuple[str, dict]]) -> list[tuple[float, str, dict]]:
        """Score pages against a query: every query word should appear, or nearly, in the path."""
        words = norm(query).split()
        out = []
        for site, p in pages:
            name, whole = norm(p["path"][-1]), norm(" ".join([site, *p["path"]]))
            if norm(query) == name or norm(query) == norm(" ".join(p["path"])):
                out.append((10.0, site, p))
                continue
            score = 0.0
            for w in words:
                stem = w[:-1] if len(w) > 3 and w.endswith("s") else w
                if stem in name:
                    score += 1.0
                elif stem in whole:
                    score += 0.6
                elif (m := difflib.get_close_matches(w, whole.split(), 1, 0.8)):
                    score += 0.5 if m[0] in name else 0.3
            if words and score:
                out.append((score / len(words) - 0.01 * len(p["path"]), site, p))
        return sorted(out, key=lambda r: -r[0])

    def find(self, query: str = "", site: str = "", refresh: bool = False) -> str:
        """Pages and recipes that match, or all of them. The names can be given to open."""
        sites = [self.site(site)] if site else list(self.sites.values())
        pages, notes = [], []
        for s in sites:
            try:
                pages += [(s.name, p) for p in self.map(s, refresh)]
            except (Problem, NetError, Stuck) as e:
                notes.append(str(e))
        recipes, broken = load_recipes()
        if query:
            hits = [(site_, p) for score, site_, p in self._search(query, pages) if score >= 0.45][:15]
            if not hits and not refresh and pages:
                return self.find(query, site, refresh=True)  # maybe it is new: read the menus again
            words = norm(query).split()
            recipes = {n: f for n, f in recipes.items() if any(w in norm(f"{n.replace('_', ' ')} {f.__doc__}") for w in words)}
            pages = hits
        month_ago = date.fromtimestamp(time.time() - 30 * 86400).isoformat()
        lines, last = [], None
        for name, p in pages:
            group = " > ".join([name, *p["path"][:-1]])
            if group != last and not query:
                lines.append(f"{group}:")
            last = group
            new = "  (NEW)" if p.get("since", "") > month_ago else ""
            lines.append(f"{group} > {p['path'][-1]}{new}" if query else f"  {p['path'][-1]}{new}")
        if recipes:
            lines += ["recipes (use run):"] + [f"  {describe(f, self.sites)}" for f in recipes.values()]
        lines += [f"recipe file {n} is broken: {why}" for n, why in broken.items()] + notes
        self._news = []  # just shown, marked NEW
        return "\n".join(lines) or f"Nothing matches {query!r}. Call find() with no query to see every page."

    # ------------------------------------------------------------ opening pages

    def _slot(self, site: Site) -> Live:
        """Room for one more open page. The one unused for longest is dropped."""
        with self._lock:
            self._count += 1
            used = {l.window for l in self.live.values()}
            if len(self.live) >= MAX_OPEN:
                old = next(iter(self.live))
                used.discard(self.live.pop(old).window)
            window = next(w for w in range(21, 21 + MAX_OPEN + 1) if w not in used)
            live = Live(site, f"p{self._count}", window)
            self.live[live.id] = live
            return live

    def resolve(self, target: str) -> tuple[Site, str, str]:
        """(site, address, name) for a page name, 'site:name', a path or a full address."""
        target = target.strip()
        if target.startswith(("http://", "https://")):
            host = urlsplit(target).hostname
            site = next((s for s in self.sites.values() if host in s.cfg.hosts), None)
            if not site:
                raise Problem(f"{host} is not one of the sites this tool may open ({', '.join(h for s in self.sites.values() for h in s.cfg.hosts)}).")
            return site, target, target
        prefix, sep, rest = target.partition(":")
        only = self.sites.get(prefix.strip().lower()) if sep else None
        name = rest.strip() if only else target
        if name.startswith("/"):
            site = only or (list(self.sites.values())[0] if len(self.sites) == 1 else None)
            if not site:
                raise Problem(f"Say which site: {' or '.join(f'{s}:{name}' for s in self.sites)}")
            return site, site.absolute(name), name
        if only and norm(name) in ("", "home", "homepage"):
            if not only.home:
                raise Problem(f"Not signed in to {only.name} yet. Call login('{only.name}').")
            return only, only.home, f"{only.name} home"
        sites, problems = [only] if only else list(self.sites.values()), []
        for fresh in (False, True):
            pages = []
            for s in sites:
                try:
                    pages += [(s.name, p) for p in self.map(s, fresh)]
                except (Problem, NetError, Stuck) as e:
                    problems.append(str(e))
            query = name.replace(">", " ").replace("/", " ")
            hits = [h for h in self._search(query, pages) if h[0] >= 0.75]
            if hits:
                best = [h for h in hits if h[0] >= hits[0][0] - 0.05]
                addresses = {h[2]["url"].split("?")[0] for h in best}
                if len(addresses) == 1:
                    _, site_name, p = best[0]
                    return self.sites[site_name], p["url"], " > ".join(p["path"])
                raise Problem(f"Several pages match {name!r}: " + "; ".join(f"{h[1]}:{' > '.join(h[2]['path'])}" for h in best[:8]))
        near = [f"{h[1]}:{' > '.join(h[2]['path'])}" for h in self._search(name, pages)[:6]]
        raise Problem(" ".join([f"No page called {name!r}.", f"Closest: {'; '.join(near)}." if near else "", *dict.fromkeys(problems)]))

    def load(self, target: str) -> Live:
        """Open a page and return it ready for use. Recipes use this too."""
        site, url, name = self.resolve(target)
        live = self._slot(site)
        live.name = name
        try:
            live.show(self._with_session(site, lambda: site.open(url, live)))
        except Exception:
            self.live.pop(live.id, None)
            raise
        self._reread_daily(site)
        return live

    # ------------------------------------------------------------ steps

    def _step(self, live: Live, step: str) -> None:
        verb, _, rest = step.strip().partition(" ")
        verb, rest = verb.lower(), rest.strip()
        if verb in ("click", "press"):
            live.click(rest)
        elif verb in ("set", "fill", "choose", "select", "type"):
            label, sep, value = rest.partition("=")
            if not sep:
                raise Stuck(f"Write it as: set {rest or 'Field'} = value")
            live.set(label.strip(), value.strip().strip('"'))
        elif verb == "back":
            live.back()
        elif verb in ("tick", "check", "untick", "uncheck"):
            live.set(rest, "off" if verb.startswith("un") else "on")
        else:
            raise Stuck(f"Unknown step {step!r}. Steps are: click X | set Field = value | tick X | untick X | back")

    def open(self, page: str | list[str] = "", do: list[str] | str = (), grep: str = "", full: bool = False) -> str:
        """Open pages, or carry on with an open one, take steps, and describe the result."""
        if isinstance(page, list) and len(page) > 1:
            if do:
                raise Problem("Steps work on one page at a time.")

            def one(p: str) -> str:
                try:
                    return self.open(p, grep=grep, full=full)
                except (Problem, Stuck, NetError) as e:
                    return f"{p}: {e}"

            with ThreadPoolExecutor(5) as pool:
                return "\n\n".join(pool.map(one, page))
        page = page[0] if isinstance(page, list) and page else page or ""
        steps = [do] if isinstance(do, str) and do else list(do)
        before = None
        self._held = {}  # the page may change now, so an earlier yes no longer covers it
        if page in self.live:
            live = self.live[page]
        elif page:
            live = self.load(page)
        elif self.live:
            live = self.live.get(self.current) or next(reversed(self.live.values()))
        else:
            raise Problem("No page is open. Name one, or call find to see what there is.")
        self.current = live.id
        if page in self.live or not page:
            before = live.page
        with live.lock:
            done = []
            for step in steps:
                try:
                    self._with_session(live.site, lambda step=step: self._step(live, step))
                    done.append(step)
                except NeedsCommit as n:
                    self.pending = n
                    left = steps[len(done) + 1 :]
                    return self._ask(n, done, left)
                except Stuck as e:
                    said = f"Could not do {step!r}: {e}"
                    return f"Did: {'; '.join(done)}.\n{said}\n\n{self.show(live, grep=grep, full=full, before=before)}" if done else f"[{live.id}] {said}"
            return self.show(live, grep=grep, full=full, before=before if steps else None)

    def _ask(self, n: NeedsCommit, done: list[str], left: list[str]) -> str:
        """Explain a held-back click, with what the form would send."""
        fields = [f for f in n.live.page.fields if f.kind != "password" and f.key][:25]
        filled = "\n".join(f"  {f.shown()}" for f in fields if f.value) or "  (nothing filled in)"
        asks = n.action.how.get("asks", "")
        return (f"HELD BACK: [{n.action.name}] on {n.live.id} ({n.live.page.title}) changes something for real, so it has not been pressed.\n"
                + (f"Done before it: {'; '.join(done)}\n" if done else "") + (f"The site itself asks: {asks}\n" if asks else "")
                + f"The form as it stands:\n{filled}\nTell the user what this will do. After a clear yes: commit(press={n.action.name!r}, page={n.live.id!r})"
                + (f"\nStill to do afterwards: {'; '.join(left)}" if left else ""))

    def _hold_again(self, press: str) -> NeedsCommit | None:
        """Find a button that an earlier run held back, as when `bits do` and `bits commit`
        are typed one after the other. Its page was kept exactly as it stood then."""
        held, self._held = self._held, {}
        live = self.live.get(held.get("page", ""))
        if live and norm(press) in [norm(name) for name in held["names"]]:
            try:
                live.click(held["names"][0])
            except NeedsCommit as n:
                return n
        return None

    def commit(self, press: str, page: str = "") -> str:
        """Press one held-back button. Only for things the user has just agreed to."""
        n = self.pending or self._hold_again(press)
        if n is None or (page and n.live.id != page) or norm(press) not in (norm(n.action.name), norm(n.action.label)):
            raise Problem("Nothing with that name is waiting. First try it with open(..., do=['click ...']); if it changes something it is held back, and then commit can press it.")
        self.pending = None
        if not n.still_stands():
            raise Problem(f"The page or its values changed after [{n.action.name}] was held back, so the user's yes no longer covers it. Click it again with open, and ask again.")
        with n.live.lock:
            before = n.live.page
            n.live.approved.add(n.action.name)
            try:
                self._with_session(n.live.site, lambda: n.live.click(n.action.name))
            except NeedsCommit as again:
                self.pending = again
                return self._ask(again, [], [])
            finally:
                n.live.approved.clear()
            return f"Pressed [{n.action.name}]. Check below that the site accepted it.\n\n{self.show(n.live, before=before)}"

    # ------------------------------------------------------------ describing a page

    def show(self, live: Live, grep: str = "", full: bool = False, before=None) -> str:
        page = live.page
        text = page.text
        head = f"[{live.id}] {live.site.name}: {live.name or page.title}" + (f" | {page.title}" if live.name and norm(page.title) not in norm(live.name) else "")
        notes = [f"> {n}" for n in live.notes]
        live.notes = []
        if grep:
            want = re.compile(grep, re.I)
            lines = text.split("\n")
            keep = {j for i, line in enumerate(lines) if want.search(line) for j in (i, *([k for k in range(i, -1, -1) if lines[k].startswith("| ") and "row" in lines[k][-12:]][:1] if line.startswith("| ") else []))}
            text = "\n".join(lines[i] for i in sorted(keep)) or f"(no line matches {grep!r}; {len(lines)} lines on the page)"
        elif before is not None and not full and before is not page:
            text = self._changes(before.text, text)
        elif before is page and not full:  # only fields were changed
            text = "Filled in, nothing sent yet:\n" + "\n".join(f.shown() for f in page.fields if f.value)[:3000]
        if len(text) > LIMIT and not full:
            cut = text.rfind("\n", 0, LIMIT)
            text = f"{text[:cut]}\n... {text[cut:].count(chr(10))} more lines. Use grep='words' to pick lines, or full=true."
        end = f"\n(+{page.menu} site menu links, not shown)" if page.menu else ""
        if self._news:
            end += f"\nNew on the site: {'; '.join(self._news[:8])}. Mention it to the user if it matters."
            self._news = []
        return "\n".join([head, *notes, text]) + end

    @staticmethod
    def _changes(old: str, new: str) -> str:
        """If most of the page stayed the same, only say what changed."""
        a, b = old.split("\n"), new.split("\n")
        match = difflib.SequenceMatcher(None, a, b, autojunk=False)
        if len(b) < 12 or match.ratio() < 0.6:
            return new
        out = []
        for op, i1, i2, j1, j2 in match.get_opcodes():
            if op != "equal":
                out += [f"- {x}" for x in a[i1:i2]][:8] + [f"+ {x}" for x in b[j1:j2]]
        return "\n".join(["(same page, changes only)", *out]) if out else "(the page did not change)"

    # ------------------------------------------------------------ recipes

    def run(self, recipe: str = "", args: dict | None = None) -> str:
        good, bad = load_recipes()
        if recipe not in good:
            known = "\n".join(f"  {describe(f, self.sites)}" for f in good.values()) or "  (none yet)"
            broken = "".join(f"\n{n} is broken: {why}" for n, why in bad.items())
            return (f"No recipe called {recipe!r}.\n" if recipe else "") + f"Recipes:\n{known}{broken}"
        fn, args = good[recipe], dict(args or {})
        names = inspect.signature(fn).parameters
        unknown = set(args) - set(names)
        if unknown:
            raise Problem(f"{recipe} has no option {', '.join(sorted(unknown))}. It is {describe(fn, self.sites)}")
        given = {n: SiteHandle(self, self.sites[n]) for n in names if n in self.sites}
        before, keep = set(self.live), None
        try:
            result = fn(**given, **args)
            keep = result if isinstance(result, Live) else None
            return self.format(result)
        except NeedsCommit as n:
            self.pending, keep = n, n.live
            return self._ask(n, [f"recipe {recipe}"], [])
        except Stuck as e:
            raise Problem(f"Recipe {recipe} got stuck, the page may have changed: {e}\nSee recipes/ to fix it.") from None
        finally:  # pages a recipe opened along the way are closed again
            for ident in set(self.live) - before:
                if keep is None or ident != keep.id:
                    self.live.pop(ident, None)
            if keep is not None:
                self.current = keep.id

    def format(self, value) -> str:
        """Print whatever a recipe returns: a page, a table, rows, or text."""
        if isinstance(value, Live):
            return self.show(value)
        if isinstance(value, Table):
            return "\n".join([value.title, f"| {' | '.join(value.head)} |", *(f"| {' | '.join(r)} |" for r in value.rows)]).strip()
        if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            head = list(dict.fromkeys(k for v in value for k in v))
            return "\n".join([f"| {' | '.join(head)} |", *(f"| {' | '.join(str(v.get(h, '')) for h in head)} |" for v in value)])
        if isinstance(value, dict):
            return "\n".join(f"{k}: {self.format(v)}" if not isinstance(v, (list, Table)) else f"## {k}\n{self.format(v)}" for k, v in value.items())
        if isinstance(value, list):
            return "\n".join(self.format(v) for v in value)
        return str(value)

    # ------------------------------------------------------------ looking underneath

    def look(self, what: str = "forms", page: str = "", grep: str = "") -> str:
        """The code behind a page, for writing recipes and fixing the reader."""
        live = self.live.get(page or self.current) or (next(reversed(self.live.values())) if self.live and not page else None)
        if what == "requests":
            sites = [live.site] if page and live else self.sites.values()
            rows = [f"{r['status']} {r['method']:4} {r['ms']:>5} ms {r['kb']:>6} KB  {r['url'].split('?')[0]}" for s in sites for r in s.http.log]
            return "\n".join(rows[-40:]) or "No requests yet."
        if live is None:
            raise Problem(f"No open page {page!r}." if page else "No page is open.")
        p = live.page
        if what == "forms":
            out = [f"{p.url}\nfields (name = what the site calls it):"]
            out += [f"  {f.name!r} {f.kind} name={f.key}{' sends itself on change' if f.auto else ''}{' read-only' if f.readonly else ''}" for f in p.fields]
            out += ["buttons and links:"] + [f"  {a.name!r} -> {a.how}  [{live.site.verdict(a)}]" for a in p.actions]
            text = "\n".join(out)
        elif what == "html":
            text = p.source
        elif what == "scripts":
            text = "\n".join([*(f"<script src={s.get('src')}>" for s in p.tree.iter("script") if s.get("src")), *(s.text for s in p.tree.iter("script") if s.text)])
        elif what == "text":
            text = p.text
        else:
            raise Problem("look at one of: forms, html, scripts, text, requests")
        text = re.sub(r"((?:ICSID|__VIEWSTATE\w*|__EVENTVALIDATION)[^>]{0,60}?value=['\"])[^'\"]{12,}", r"\1<hidden>", text)
        if grep:
            want, lines = re.compile(grep, re.I), text.split("\n") if what != "html" else re.split(r"(?=<(?:tr|div|table|form|input|select|a|li|script)\b)", text)
            text = "\n".join(line.strip()[:600] for line in lines if want.search(line)) or f"Nothing matches {grep!r}."
        return text[:LIMIT * 2] + (f"\n... cut, {len(text)} characters in all. Use grep." if len(text) > LIMIT * 2 else "")
