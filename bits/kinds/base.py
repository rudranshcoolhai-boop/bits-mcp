"""Any website made of links and forms. Other kinds build on this."""
from __future__ import annotations

import difflib
import re
import threading
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from .. import guard
from ..net import Http, NetError
from ..page import Action, Field, Page, Reader, Table, norm, squash
from ..paths import RUNTIME, STATE
from ..session import load, save_private
from ..sites import SiteConfig

FILES = Path("~/Downloads/bits").expanduser()


class SignedOut(Exception):
    """The site no longer knows us."""


class Stuck(Exception):
    """A step could not be done. The message says why and what is possible instead."""


class NeedsCommit(Exception):
    """A click that changes something was held back."""

    def __init__(self, live: "Live", action: Action):
        super().__init__(action.name)
        self.live, self.action = live, action
        self.page, self.form = live.page, live.filled_in()

    def still_stands(self) -> bool:
        """Is this the same page with the same values the user was told about?"""
        return self.live.page is self.page and self.live.filled_in() == self.form


class Saved(Exception):
    """The site answered with a file instead of a page."""

    def __init__(self, path: Path, kind: str):
        super().__init__(f"Saved file: {path} ({kind}, {path.stat().st_size / 1024:.0f} KB)")
        self.path = path


class Site:
    kind = "forms"
    reader_class = Reader

    def __init__(self, cfg: SiteConfig):
        self.cfg, self.name = cfg, cfg.name
        self._cookie_file = RUNTIME / "sessions" / f"{cfg.name}.json"
        self._memory_file = STATE / "sites" / f"{cfg.name}.json"
        self.memory: dict = load(self._memory_file, {})  # things learned about the site
        self.http = Http(cfg.hosts, load(self._cookie_file, []))

    # ------------------------------------------------------------ addresses

    @property
    def home(self) -> str | None:
        """The page people land on after signing in."""
        return self.memory.get("home")

    def absolute(self, url: str, base: str | None = None) -> str:
        return urljoin(base or self.cfg.base + "/", url)

    def address(self, url: str, live: "Live") -> str:
        """Final say on an address before it is opened."""
        return self.absolute(url, live.page.url if live.page else None)

    # ------------------------------------------------------------ session

    def signed_out(self, r) -> bool:
        """Does this response mean the session is gone?"""
        if r.is_redirect:
            return True  # sent off the site, to an identity provider
        path, login = str(r.url.path).lower(), urlsplit(self.cfg.login_url).path.lower()
        return path == login or 'type="password"' in r.text

    def signed_in(self) -> bool:
        if not self.home or not self.http.get_cookies():
            return False
        return not self.signed_out(self.http.request("GET", self.home))

    def adopt(self, cookies: list[dict], tabs: list[str]) -> bool:
        """Try the cookies of the sign-in window. True once they open a private page."""
        if not cookies:
            return False
        self.http.set_cookies(cookies)
        if not self.home:
            for url in tabs:
                if self.http.allowed(url) and self._is_private(url):
                    self.remember(home=url)
                    break
        if self.signed_in():
            self.save_session()
            return True
        return False

    def _is_private(self, url: str) -> bool:
        """A page only counts as proof of sign-in if a stranger cannot open it."""
        try:
            return self.signed_out(Http(self.cfg.hosts).request("GET", url)) and not self.signed_out(self.http.request("GET", url))
        except NetError:
            return False

    def save_session(self) -> None:
        save_private(self._cookie_file, self.http.get_cookies())

    def remember(self, **facts) -> None:
        self.memory.update(facts)
        save_private(self._memory_file, self.memory)

    def verdict(self, a: Action) -> str:
        return guard.verdict(a.label, a.how, a.how.get("asks", ""), self.cfg.raw.get("safe", ()))

    # ------------------------------------------------------------ pages

    def reader(self, offline: bool = False) -> Reader:
        return self.reader_class(self.cfg.raw.get("furniture"))

    def receive(self, r) -> Page:
        """Turn a response into a page, or save it if it is a file."""
        if self.signed_out(r):
            raise SignedOut(self.name)
        kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind not in ("text/html", "application/xhtml+xml", "text/xml", "") or "attachment" in r.headers.get("content-disposition", ""):
            raise Saved(self._save_file(r), kind)
        if r.status_code >= 400:
            raise Stuck(f"The site answered {r.status_code} for {r.url.path}. The page may have moved: try find.")
        return Page(r.text, str(r.url), self.reader())

    @staticmethod
    def _save_file(r) -> Path:
        named = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", r.headers.get("content-disposition", ""))
        name = unquote(named[1] if named else str(r.url.path).rsplit("/", 1)[-1]) or "file"
        name = re.sub(r"[^\w.() -]", "_", Path(name).name).lstrip(".") or "file"
        FILES.mkdir(parents=True, exist_ok=True)
        path, n = FILES / name, 1
        while path.exists() and path.read_bytes() != r.content:
            path, n = FILES / f"{Path(name).stem} ({n}){Path(name).suffix}", n + 1
        path.write_bytes(r.content)
        return path

    def open(self, url: str, live: "Live") -> Page:
        url = self.address(url, live)
        if guard.SIGN_OUT_URL.search(url):
            raise Stuck("That address signs the user out, so it is not opened.")
        if not self.http.allowed(url) and not url.startswith("http://"):
            raise Stuck(f"That link leaves {self.name}: {url}")
        came_from = live.page.url if live.page else self.home  # some ERP pages fail without it
        return self.receive(self.http.request("GET", url, headers={"Referer": came_from} if came_from else {}))

    def send(self, live: "Live", how: dict) -> Page:
        """Do what a click does."""
        if how["do"] == "open":
            return self.open(how["url"], live)
        extra = [(how["key"], how["value"])] if how.get("key") else []
        return self.post(live, extra)

    def way_back(self, live: "Live") -> dict | None:
        """How to leave a dialog, if this page is one."""
        return None

    # ------------------------------------------------------------ forms

    def form_of(self, tree, el=None):
        form = next(el.iterancestors("form"), None) if el is not None else None
        forms = tree.forms
        form = form if form is not None else next((f for f in forms if (f.get("method") or "").lower() == "post"), forms[0] if forms else None)
        if form is None:
            raise Stuck("This page has no form to send.")
        return form

    def values(self, form) -> list[tuple[str, str]]:
        """What a browser would send for this form: ticked boxes and filled fields,
        never the text of buttons that were not pressed."""
        out = []
        tree = form.getroottree().getroot()
        main = form is self.form_of(tree)  # fields left outside any form tag belong to the main one
        for el in tree.iter("input", "select", "textarea"):
            owner = next(el.iterancestors("form"), None)
            if owner is not form and not (main and owner is None):
                continue
            name, kind = el.get("name"), (el.get("type") or "text").lower()
            if not name or el.get("disabled") is not None:
                continue
            if el.tag == "select":
                options = list(el.iter("option"))
                chosen = [o for o in options if o.get("selected") is not None] or ([] if el.get("multiple") is not None else options[:1])
                out += [(name, o.get("value", squash(o.text_content()))) for o in (chosen if el.get("multiple") is not None else chosen[-1:])]
            elif el.tag == "textarea":
                out.append((name, el.text or ""))
            elif kind in ("checkbox", "radio"):
                out += [(name, el.get("value", "on"))] if el.get("checked") is not None else []
            elif kind not in ("submit", "button", "image", "reset", "file"):
                out.append((name, el.get("value", "")))
        return out

    def post(self, live: "Live", extra: list[tuple[str, str]], el=None, to: str | None = None) -> Page:
        form = self.form_of(live.page.tree, el)
        replaced = {k for k, _ in extra}
        data = [(k, v) for k, v in self.values(form) if k not in replaced] + extra
        url = self.absolute(to or form.get("action") or live.page.url, live.page.url)
        if (form.get("method") or "get").lower() == "get":
            return self.receive(self.http.request("GET", url, params=data))
        body: dict[str, list[str]] = {}
        for k, v in data:
            body.setdefault(k, []).append(v)
        files = {f.key: (Path(f.value).name, Path(f.value).read_bytes()) for f in live.page.fields if f.kind == "file" and f.value}
        if files or "multipart" in (form.get("enctype") or ""):
            files |= {f.key: ("", b"") for f in live.page.fields if f.kind == "file" and f.key not in files}
            return self.receive(self.http.request("POST", url, data=body, files=files, headers={"Referer": live.page.url}))
        return self.receive(self.http.request("POST", url, data=body, headers={"Referer": live.page.url}))

    def write(self, live: "Live", field: Field, value: str) -> None:
        """Put a value into the page's own form, the way typing or ticking would."""
        el = field.el
        if field.kind == "select":
            for o in el.iter("option"):
                o.attrib.pop("selected", None)
                if o.get("value", squash(o.text_content())) == value:
                    o.set("selected", "selected")
        elif field.kind == "radio":
            for r in live.page.tree.iter("input"):
                if r.get("type", "").lower() == "radio" and r.get("name") == field.key:
                    r.attrib.pop("checked", None)
                    if r.get("value", "on") == value:
                        r.set("checked", "checked")
        elif field.kind == "check":
            el.set("checked", "checked") if value else el.attrib.pop("checked", None)
        elif field.kind == "text":
            if el.tag == "textarea":
                el.text = value
            else:
                el.set("value", value)
        field.value = value

    # ------------------------------------------------------------ map

    def crawl(self) -> list[dict]:
        """Every page the site's own menus lead to: {"path": [...], "url": ...}."""
        if not self.home:
            return []
        live = Live(self, "map", 0)
        live.show(self.open(self.home, live))
        found = {}
        for a in live.page.actions:
            if a.how["do"] == "open" and self.verdict(a) == "free" and (url := self.absolute(a.how["url"], live.page.url)) and self.http.allowed(url.replace("http://", "https://")):
                found.setdefault(url.split("#")[0], {"path": [a.label], "url": url})
        return list(found.values())


class Live:
    """A page in use. Recipes work with this directly:

        p = erp.open("View Grades")
        p.set("Term", "First Semester")
        p.click("Continue")
        rows = p.table("Class").dicts()
    """

    def __init__(self, site: Site, ident: str, window: int):
        self.site, self.id, self.window = site, ident, window
        self.page: Page | None = None
        self.name = ""
        self.notes: list[str] = []
        self.trail: list[str] = []  # addresses of the pages before this one
        self.approved: set[str] = set()  # labels `commit` may press
        self.lock = threading.RLock()

    # -- reading

    @property
    def text(self) -> str:
        return self.page.text

    @property
    def tables(self) -> list[Table]:
        return self.page.tables

    def table(self, text: str = "") -> Table:
        t = self.page.find_table(text)
        if t is None:
            raise Stuck(f"No table about {text!r} here. Tables: {[x.title or x.head for x in self.page.tables]}")
        return t

    def filled_in(self) -> list[tuple[str, str]]:
        return [(f.key, f.value) for f in self.page.fields]

    def show(self, page: Page) -> "Live":
        self.page = page
        return self

    # -- doing

    def _act(self, how: dict) -> "Live":
        here = self.page.url
        try:
            self.show(self.site.send(self, how))
            if self.page.url != here:
                self.trail.append(here)
        except Saved as s:
            self.notes.append(str(s))
        return self

    def back(self) -> "Live":
        """Leave a dialog, or return to the page before this one."""
        if way := self.site.way_back(self):
            return self._act(way)
        if not self.trail:
            raise Stuck("There is no page before this one.")
        return self.show(self.site.open(self.trail.pop(), self))

    @staticmethod
    def _pick(items: list, wanted: str, what: str):
        """The item called `wanted`. Accepts the printed name, part of it, or 'name @ text on the same line'."""
        if not items:
            raise Stuck(f"This page has no {what}s.")
        name, _, near = wanted.partition(" @ ")
        exact = name.strip().strip("[]{}")
        pool = [i for i in items if norm(near) in norm(i.line)] if near else items
        if not pool:
            raise Stuck(f"Nothing near {near!r} on this page.")
        for test in (lambda i: i.name == exact, lambda i: i.name.lower() == exact.lower(), lambda i: norm(i.label) == norm(exact),
                     lambda i: norm(exact) and norm(i.label).startswith(norm(exact) + " "),
                     lambda i: norm(exact) and re.search(rf"\b{re.escape(norm(exact))}\b", norm(i.label))):
            hits = [i for i in pool if test(i)]
            hits = [h for h in hits if h.line != "(menu)"] or hits
            if len(hits) == 1 or (hits and all(h.__dict__.get("how") == hits[0].__dict__.get("how") for h in hits) and what == "button"):
                return hits[0]
            if hits:
                raise Stuck(f"{len(hits)} {what}s match {exact!r}: {', '.join(repr(h.name) for h in hits[:12])}. Use one of these names, or '{exact} @ some text on that line'.")
        close = difflib.get_close_matches(norm(exact), [norm(i.label) for i in pool], 5, 0.5)
        names = [i.name for i in pool if norm(i.label) in close] or [i.name for i in pool][:25]
        raise Stuck(f"No {what} called {exact!r}. " + (f"Did you mean: {', '.join(map(repr, names))}" if names else f"This page has no {what}s."))

    def action(self, label: str) -> Action:
        return self._pick(self.page.actions, label, "button")

    def field(self, label: str) -> Field:
        return self._pick(self.page.fields, label, "field")

    def click(self, label: str) -> "Live":
        a = self.action(label)
        verdict = self.site.verdict(a)
        if verdict == "out":
            raise Stuck("That would sign the user out, so it is not pressed.")
        if verdict == "pay":
            raise Stuck(f"'{a.name}' is a payment. This tool never pays: ask the user to do it in their own browser at {self.page.url}")
        if verdict == "commit" and a.name not in self.approved:
            raise NeedsCommit(self, a)
        self.approved.discard(a.name)
        return self._act(a.how)

    def set(self, label: str, value) -> "Live":
        f = self.field(label)
        if f.kind == "password":
            raise Stuck("Passwords are typed by the user in the sign-in window, never here.")
        if f.readonly:
            raise Stuck(f"'{f.name}' cannot be changed on this page.")
        value = str(value)
        if f.kind == "check":
            on = value.strip().lower() in ("on", "yes", "true", "1", "x", "tick", "checked")
            value = (f.el.get("value") or "on") if on else ""
        elif f.options:
            value = self._choice(f, value)
        elif f.kind == "file":
            path = Path(value.lstrip("@")).expanduser()
            if not path.is_file():
                raise Stuck(f"No such file: {path}")
            value = str(path)
        self.site.write(self, f, value)
        return self._act(f.auto) if f.auto else self

    def _choice(self, f: Field, wanted: str) -> str:
        if wanted == "?":
            raise Stuck(f"'{f.name}' offers: {' | '.join(t or '(blank)' for _, t in f.options)}")
        for test in (lambda v, t: t.lower() == wanted.lower() or v == wanted, lambda v, t: norm(wanted) and norm(t).startswith(norm(wanted)),
                     lambda v, t: norm(wanted) and norm(wanted) in norm(t)):
            hits = [v for v, t in f.options if test(v, t)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                break
        raise Stuck(f"{'Several choices match' if hits else 'No choice'} {wanted!r} for '{f.name}'. Choices: {' | '.join(t or '(blank)' for _, t in f.options)[:1500]}")
