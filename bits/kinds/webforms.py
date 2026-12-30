"""ASP.NET WebForms (SWD): one big form per page, and links that post it back."""
from __future__ import annotations

import html
import re

from ..page import Page, Reader
from .base import Live, Site

POSTBACK = re.compile(r"__doPostBack\(\s*\\?['\"]([^'\"\\]*)\\?['\"]\s*,\s*\\?['\"]([^'\"\\]*)\\?['\"]")
OPTIONS = re.compile(r"WebForm_PostBackOptions\(\s*\"([^\"]*)\",\s*\"([^\"]*)\",\s*\w+,\s*\"[^\"]*\",\s*\"([^\"]*)\"")
ASKS = re.compile(r"confirm\(\s*(['\"])(.*?)\1", re.S)


class WebFormsReader(Reader):
    def click(self, el) -> dict | None:
        code = html.unescape(f"{el.get('onclick') or ''} {el.get('href') or ''}")
        asks = {"asks": m[2]} if (m := ASKS.search(code)) else {}
        submit = el.tag in ("input", "button") and el.get("type", "submit" if el.tag == "button" else "").lower() in ("submit", "image")
        if submit:
            to = OPTIONS.search(code)
            return {"do": "submit", "key": el.get("name", ""), "value": el.get("value", ""), "to": to[3] if to else "", "button": True} | asks
        if m := OPTIONS.search(code):
            return {"do": "postback", "target": m[1], "arg": m[2], "to": m[3]} | asks
        if (m := POSTBACK.search(code)) and not (el.tag == "a" and (el.get("href") or "").strip() and "javascript:" not in el.get("href")):
            return {"do": "postback", "target": m[1], "arg": m[2], "to": ""} | asks
        return super().click(el)

    def auto(self, el) -> dict | None:
        code = html.unescape(f"{el.get('onchange') or ''} {el.get('onclick') or ''}")
        m = POSTBACK.search(code)
        return {"do": "postback", "target": m[1], "arg": m[2], "to": ""} if m else None


class WebForms(Site):
    kind = "webforms"
    reader_class = WebFormsReader

    def send(self, live: Live, how: dict) -> Page:
        if how["do"] == "open":
            return self.open(how["url"], live)
        target, arg = (how["target"], how["arg"]) if how["do"] == "postback" else ("", "")
        extra = [("__EVENTTARGET", target), ("__EVENTARGUMENT", arg)]
        if how.get("key"):
            extra.append((how["key"], how["value"]))
        return self.post(live, extra, to=how.get("to") or None)
