"""Oracle PeopleSoft (the ERP).

A page is one form called winN. Every button calls submitAction_winN(form, 'NAME'),
which posts the whole form with ICAction=NAME. With ICAJAX=0 the server answers
with a complete new page, dialogs and look-ups included, so no JavaScript is needed.
The number in /psc/sisprd_N/ is a workspace on the server: one per open page.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote

from lxml import html as LH

from ..page import Action, Page, Reader, parse_piece, squash, tidy, words
from .base import Live, Site, Stuck

ACTION = re.compile(r"\b[a-z]*Action\d*_\w+\(\s*[\w.]+\s*,\s*(?:'([^']+)'|\"([^\"]+)\"|this\.(?:id|name))", re.I)
LAUNCH = re.compile(r"(?:LaunchURL\([^,]*,|OpenIn\w+\(|DoPortalUrl\(|DoAJAXTransfer\(|openUrl\w*\()\s*(['\"])(.+?)\1")
GROUPLET = re.compile(r"\['([^']+)','\d+','(https?://[^']*|/ps[^']*)?','([^']*)'")
FURNITURE_ID = re.compile(r"^(PT_HEADER|PT_SKIPNAV\w*|PT_SIDE2|PT_FOOTER|popupDragFrame|win\d+divPSTOOLSHIDDENS|win\d+(MO|Help)popup\w+|pt_\w+|NEWWIN|HELP|CUSTPAGE)$")
FURNITURE_CLASS = re.compile(r"(?<![\w-])(psc_hidden|psc_invisible|ps_ag-header-buttons-wrapper|PTHIDDEN)(?![\w-])")
# Titles of boxes drawn without a title. Only on the title cell: the same class on a table is the box itself, with content.
UNSEEN_TITLE = re.compile(r"\b(PTTRANSPARENT|P[AS]GROUPBOXLABELINVISIBLE)\b")
HEADING = re.compile(r"\b(PSGROUPBOXLABEL|PAGROUPBOXLABEL(?!INVISIBLE)\w*|PSLEVEL\dGRIDLABEL|PAPAGETITLE|PATRANSACTIONTITLE|SSSPAGETITLE|PTCPGRIDTITLE)\b")
MESSAGE = re.compile(r'addMsg\("((?:[^"\\]|\\.)*)"\)', re.S)
DIALOG = re.compile(r"var b(?:DoModal|PromptPage)_win\d+\s*=\s*true")
CODE_WORDS = {"DERIVED", "WRK", "WRK2", "TBL", "LINK", "BTN"}
TOOLBAR = ("#ICCustPage", "$delete_personalization")  # "Personalize Page" and friends


class PeopleSoftReader(Reader):
    furniture = "nav"

    def __init__(self, furniture=None, fetch=None):
        super().__init__(furniture)
        self.fetch = fetch

    def read(self, page: Page) -> None:
        self.dialog = bool(DIALOG.search(page.source))
        super().read(page)

    def hidden(self, el) -> bool:
        if self.dialog and el.get("id") == "PT_HEADER":
            return False  # a dialog keeps its Cancel button up there
        if FURNITURE_ID.match(el.get("id") or "") or FURNITURE_CLASS.search(el.get("class") or ""):
            return True
        if el.tag in ("td", "th", "span") and UNSEEN_TITLE.search(el.get("class") or "") and el.find(".//table") is None:
            return True
        if "ps_box-label" in (el.get("class") or "") and "psc_label-none" in (el.getparent().get("class") or ""):
            return True
        return super().hidden(el)

    def is_heading(self, el) -> bool:
        return super().is_heading(el) or bool(HEADING.search(el.get("class") or ""))

    def click(self, el) -> dict | None:
        code = unquote(f"{el.get('onclick') or ''} {el.get('href') or ''}")
        if m := ACTION.search(code):
            name = m[1] or m[2] or el.get("id") or el.get("name")
            if name in TOOLBAR:
                return None
            button = el.tag in ("input", "button") or re.search(r"\b(PSPUSHBUTTON|ps-button)\b", el.get("class") or "")
            return {"do": "ps", "action": name} | ({"button": True} if button else {}) | self._asks(el, name)
        if m := LAUNCH.search(code):
            return {"do": "open", "url": m[2]}
        ident = el.get("id") or el.get("name") or ""
        if ident.startswith("#IC") and ident not in TOOLBAR and (el.tag == "input" or el.get("role") == "button"):
            return {"do": "ps", "action": ident, "button": True} | self._asks(el, ident)
        href = (el.get("href") or "").strip()
        if href and "skipcnav" not in href and not href.startswith(("#", "javascript:")):
            return {"do": "open", "url": href}
        if (m := re.search(r"window\.open\(\s*(['\"])(https?://.+?|/.+?)\1", code)) and "docs.oracle.com" not in m[2]:
            return {"do": "open", "url": m[2]}
        return None

    def quiet(self, label: str, how: dict) -> bool:
        return bool(re.match(r"(Collapse section|Personalize|Zoom|Show tabs)\b", label)) and how["do"] == "ps"

    def noise(self, line: str) -> bool:
        pager = re.fullmatch(r"(?:View All )?\|? ?First (?:(\d+)-)?(\d+) of (\d+) Last", line)
        return super().noise(line) or bool(pager and pager[2] == pager[3] and (pager[1] or "1") == "1")

    def _asks(self, el, name: str) -> dict:
        """OK or Yes on a question the server put up: pressing it is the decision."""
        if name not in ("#ICOK", "#ICYes", "#ICSave") or not any(self.page.tree.xpath("//*[@id=$i]", i=i) for i in ("#ICCancel", "#ICNo")):
            return {}
        said = squash(self.page.tree.find("body").text_content())
        return {"asks": said[:300]} if len(said) < 1500 else {}

    def auto(self, el) -> dict | None:
        code = f"{el.get('onchange') or ''} {el.get('onclick') or ''}"
        return {"do": "ps", "action": el.get("name") or el.get("id")} if "submitAction_" in code else None

    def prepare(self, page: Page) -> None:
        tree = page.tree
        if self.fetch:
            self._fill_grouplets(page)
        ids = {e.get("id"): e for e in tree.iter() if isinstance(e.tag, str) and e.get("id")}
        # Classic pages put a label and its value in different table rows. They
        # share an id (win0divXlbl and win0divX), so bring them back together.
        for ident, box in ids.items():
            if "lbl" not in ident or box.tag != "div" or not ident.startswith("win"):
                continue
            head, _, tail = ident.rpartition("lbl")
            value = ids.get(head + tail)
            text = squash(box.text_content()).rstrip(" :*")
            if value is None or not text:
                continue
            if any(a is value for a in box.iterancestors()):  # new style: label sits inside the value's box
                if (inner := box.find("span")) is not None and value.find(".//select") is None and value.find(".//input") is None:
                    inner.text = f"{text}: "
                continue
            if value.xpath(".//input[not(@type='hidden')] | .//select | .//textarea"):
                continue  # printed with its field
            tag = LH.Element("span")
            tag.text, tag.tail = f"{text}: ", value.text
            value.text = None
            value.insert(0, tag)
            for child in list(box):
                box.remove(child)
            box.text = None

    def messages(self, page: Page) -> list[str]:
        """ERP message boxes. A plain OK only closes the box; Yes, No and the like
        are answers the server is waiting for, so they become buttons."""
        lines = super().messages(page)
        for s in page.tree.iter("script"):
            for m in MESSAGE.finditer(s.text or ""):
                box = parse_piece(m[1].replace('\\"', '"').replace("\\'", "'"))
                text = next((squash(words(e)) for e in box.iter() if isinstance(e.tag, str) and e.get("id") == "alertmsg"), "") or squash(words(box))
                page.notices.append(text)
                line = f"! {text}"
                for b in box.iter("input", "a", "button"):
                    if (act := ACTION.search(b.get("onclick") or "")) and (label := self._label(b)):
                        name = act[1] or act[2] or b.get("id")
                        no = name in ("#ICNo", "#ICCancel", "#ICAbort", "#ICIgnore")
                        page.actions.append(Action(label, {"do": "ps", "action": name, "button": True} | ({} if no else {"asks": text})))
                        line += f" \x01{len(page.actions) - 1}\x02"
                lines.append(line)
            for url in dict.fromkeys(re.findall(r"window\.open\('(https?://[^']+)'", s.text or "")):  # a report, ready to fetch
                page.actions.append(Action(f"Open {unquote(url).rsplit('/', 1)[-1].split('?')[0]}", {"do": "open", "url": url}))
                lines.append(f"! Ready: \x01{len(page.actions) - 1}\x02")
        return lines

    def nameless(self, ident: str) -> str:
        """DERIVED_SSS_SCL_SSS_MORE_ACADEMICS$3 is better known as "more academics"."""
        code = tidy(re.sub(r"^win\d+(hdr)?div", "", ident))
        kept = [w for w in code.split("_") if len(w) > 3 and w not in CODE_WORDS]
        return " ".join(kept).lower() or code

    def _fill_grouplets(self, page: Page) -> None:
        """Some boxes are loaded separately by the page's script. Load them here too."""
        jobs = []
        for s in page.tree.iter("script"):
            if "rouplet" in (s.text or ""):
                jobs += [(m[1], m[2]) for m in GROUPLET.finditer(s.text) if m[2] and "PTNUI_LAND_REC" not in m[1]]
        jobs = [(box, url) for ident, url in dict(jobs).items() if (box := page.tree.get_element_by_id(ident, None)) is not None][:8]
        if jobs:
            with ThreadPoolExecutor(4) as pool:
                for (box, _), source in zip(jobs, pool.map(lambda j: self.fetch(j[1]), jobs)):
                    if source.strip():
                        box.append(parse_piece(source))


class PeopleSoft(Site):
    kind = "peoplesoft"

    def __init__(self, cfg):
        super().__init__(cfg)
        ps = cfg.section("peoplesoft")
        self.ps_site, self.portal, self.home_component = ps["site"], ps["portal"], ps["home"]

    # -- addresses

    @property
    def home(self) -> str:
        return self.component_url(self.home_component)

    def component_url(self, component: str, window: int | None = None) -> str:
        """Address of a page. Each window number is a separate workspace on the server."""
        suffix = f"_{window}" if window else ""
        return f"{self.cfg.base}/psc/{self.ps_site}{suffix}/{self.portal}/c/{component}"

    def address(self, url: str, live: Live) -> str:
        """Keep a page in its own workspace, and ask for the page itself (/psc/) rather than the frame around it (/psp/)."""
        url = super().address(url, live)
        return re.sub(rf"/ps[pc]/{self.ps_site}(_\w+)?/", f"/psc/{self.ps_site}_{live.window}/", url, count=1)

    def signed_out(self, r) -> bool:
        return r.is_redirect or "cmd=login" in str(r.url) or "cmd=expire" in str(r.url) or 'id="login"' in r.text[:20000]

    # -- pages

    def reader(self, offline: bool = False) -> Reader:
        return PeopleSoftReader(self.cfg.raw.get("furniture"), None if offline else self._grouplet)

    def _grouplet(self, url: str) -> str:
        r = self.http.request("GET", self.absolute(url))
        return "" if self.signed_out(r) or r.status_code >= 400 else r.text

    def receive(self, r) -> Page:
        page = super().receive(r)
        if len(page.text) < 200:  # some answers are only a script that moves on
            for s in page.tree.iter("script"):
                m = re.search(r"(?:document|window|top)\.location(?:\.href)?\s*=\s*(['\"])(.+?)\1", s.text or "")
                if m and self.http.allowed(url := self.absolute(m[2], page.url)):
                    return self.receive(self.http.request("GET", url.replace("/psp/", "/psc/")))
        return page

    def send(self, live: Live, how: dict) -> Page:
        if how["do"] == "open":
            return self.open(how["url"], live)
        return self.post(live, [("ICAJAX", "0"), ("ICNAVTYPEDROPDOWN", "0"), ("ICAction", how["action"]), ("ICXPos", "0"), ("ICYPos", "0"), ("ICResubmit", "0")])

    def way_back(self, live: Live) -> dict | None:
        return {"do": "ps", "action": "#ICCancel"} if DIALOG.search(live.page.source) else None

    def write(self, live: Live, field, value: str) -> None:
        super().write(live, field, value)
        if field.kind in ("check", "radio"):  # these carry a hidden twin: NAME$chk, or NAME$chk$3 in row 3
            twin = "$chk" if field.kind == "check" else "$rad"
            head, sep, row = field.key.rpartition("$")
            for name in (field.key + twin, f"{head}{twin}{sep}{row}"):
                for el in live.page.tree.xpath("//input[@name=$n]", n=name):
                    el.set("value", (value or "N") if field.kind == "check" else value)

    # -- map

    def crawl(self) -> list[dict]:
        """The homepage tiles with the menu behind each one, then the full Navigator tree."""
        live = Live(self, "map", 19)
        live.show(self.open(self.home, live))
        tree, found = live.page.tree, []
        tiles = []
        for s in tree.iter("script"):
            for m in GROUPLET.finditer(s.text or ""):
                if n := re.fullmatch(r"win\d+groupletPTNUI_LAND_REC_GROUPLET\$(\d+)", m[1]):
                    box = tree.xpath("//*[contains(@id, $i)]", i=f"divPTNUI_LAND_REC_GROUPLET${n[1]}")
                    name = next((squash(b.get("aria-label")) or squash(b.text_content()) for b in box if squash(b.text_content()) or b.get("aria-label")), "")
                    tiles.append((name, m[3] or m[2] or ""))

        def tile(job) -> list[dict]:
            name, target = job
            menu = re.search(r"TEMPLATE_ID(?:%3a|:)PTPPNAVCOL&scname=(\w+)", target, re.I)
            if not menu:
                return [{"path": [name], "url": target}] if target else []
            source = self._grouplet(self.component_url("PTGP_MENU.PTGP_GROUPLETS_FL.GBL?PTGP_TYPE=NavigationCollectionDataSource&PAGE=PTGP_GPLT_NV_FL"
                                                       f"&AGComp=N&TEMPLATE_ID=PTPPNAVCOL&scname={menu[1]}&ICDoModal=1&ICGrouplet=1&ICAction=GROUPLET_CONTENTS$hmodal&ICLoc=1", 19))
            steps = parse_piece(source).xpath(".//*[@steplabel and @href]")
            return [{"path": [name, squash(s.get("steplabel"))], "url": s.get("href")} for s in steps if s.get("href").startswith("http")]

        def folder(path: list[str], ident: str, depth: int = 0) -> list[dict]:
            source = self._grouplet(self.component_url(f"NUI_FRAMEWORK.PTNUI_MENU_COMP.GBL?sa=&FLDR={ident}&ICDoModal=1&ICGrouplet=1", 19))
            out = []
            for el in parse_piece(source).iter():
                code = unquote(el.get("href") or "") if isinstance(el.tag, str) else ""
                if m := re.search(r"OpenIn(ContentArea|Window)\('([^']+)'", code):
                    label = squash(el.text_content())
                    if m[1] == "Window":
                        out.append({"path": path + [label], "url": self.absolute(m[2])})
                    elif depth < 4 and (sub := re.search(r"FLDR=(\w+)", m[2])) and sub[1] != ident and label:
                        out += folder(path + [label], sub[1], depth + 1)
            return out

        with ThreadPoolExecutor(4) as pool:
            for part in pool.map(tile, tiles):
                found += part
            tops = self._menu_tops()
            for part in pool.map(lambda t: folder(["Menu", t[0]], t[1]), tops):
                found += part
        seen, unique = set(), []
        for p in found:
            key = re.sub(r"/psc/\w+/|[?&]NavColl=true|/psp/\w+/", "", p["url"])
            if key not in seen:
                seen.add(key)
                unique.append({"path": p["path"], "url": re.sub(r"[?&]NavColl=true", "", p["url"])})
        if not unique:
            raise Stuck("The ERP homepage loaded but showed no tiles.")
        return unique

    def _menu_tops(self) -> list[tuple[str, str]]:
        source = self._grouplet(self.component_url("NUI_FRAMEWORK.PTNUI_MENU_COMP.GBL?ICDoModal=1&ICGrouplet=2", 19))
        out = []
        for el in parse_piece(source).iter():
            code = unquote(el.get("href") or "") if isinstance(el.tag, str) else ""
            if (m := re.search(r"FLDR=(\w+)", code)) and squash(el.text_content()):
                out.append((squash(el.text_content()), m[1]))
        return out
