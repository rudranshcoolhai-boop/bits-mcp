"""Turn any HTML page into short text that can be read and acted on.

    [Weekly Schedule]        something to click
    [View#2]                 the second thing called "View"
    {Term: 1261}             a field and its value
    {Campus: Goa | *Pilani}  a choice; * marks the current one
    {[x] I agree}            a checkbox

What is printed is exactly what can be typed back: "click View#2",
"set Term = 1262". Nothing here knows about a particular page, so a page the
site added this morning works like any other.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from lxml import html as LH
from selectolax.lexbor import LexborHTMLParser

SKIP = {"script", "style", "noscript", "template", "head", "svg", "object", "iframe", "link", "meta"}
BLOCK = {"address", "article", "aside", "blockquote", "center", "dd", "details", "div", "dl", "dt", "fieldset", "figure", "footer", "form",
         "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "legend", "li", "main", "marquee", "nav", "ol", "p", "pre", "section", "summary",
         "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul"}
TEXT_INPUTS = {"", "text", "email", "tel", "number", "date", "datetime-local", "time", "month", "week", "search", "url", "password", "file"}
MAX_OPTIONS = 15
STATUS = re.compile(r"^(open|closed|wait ?list(ed)?|success|error|warning|enrolled|dropped|pending|approved|rejected|(in)?complete|not satisfied|satisfied|taken|in progress|planned)$", re.I)
SPACES = re.compile(r"[\s\u00a0\u200b]+")


def squash(s: str | None) -> str:
    return SPACES.sub(" ", s or "").strip()


def words(el) -> str:
    """An element's text the way it looks: inline tags do not split words, blocks do."""
    out = [el.text or ""]
    for c in el:
        if isinstance(c.tag, str) and c.tag not in SKIP | {"select", "textarea"}:
            inner = words(c)
            out.append(f" {inner} " if c.tag in BLOCK or c.tag == "br" else inner)
        out.append(c.tail or "")
    return "".join(out)


def parse(source: str):
    """HTML to a tree, by the rules browsers use, so sloppy HTML comes out the way
    it looks on screen. That result is tidy, and lxml only has to load it."""
    return LH.document_fromstring(LexborHTMLParser(source or "<html></html>").html)


def parse_piece(source: str):
    """The same for a fragment. Returns a <div> holding it."""
    return parse(f"<div>{re.sub(r'<!.CDATA.|]]>', '', source)}</div>").find("body")[0]


def tidy(ident: str) -> str:
    """A readable name from a code name, for controls that have no label at all."""
    parts = [p for p in re.split(r"[$.]", ident) if re.search(r"[A-Za-z]{2}", p)]
    return (parts[-1] if ident.startswith("ctl") else parts[0]) if parts else (ident or "field")


def norm(s: str) -> str:
    """For comparing labels: lower case, words only."""
    return " ".join(re.findall(r"[^\W_]+", s.lower()))


@dataclass(eq=False)
class Action:
    """Something clickable. `how` tells the site's kind what to send."""
    label: str
    how: dict
    el: object = None
    line: str = ""
    name: str = ""  # the label, numbered if several share it


@dataclass(eq=False)
class Field:
    label: str
    key: str  # the name the site uses
    kind: str  # text, select, check, radio, file, password
    value: str = ""
    options: list[tuple[str, str]] = field(default_factory=list)  # (value, text)
    auto: dict | None = None  # sent by itself as soon as the value changes
    el: object = None
    line: str = ""
    name: str = ""
    readonly: bool = False
    guessed: bool = False  # no label on the page, named after its code name

    def shown(self) -> str:
        if self.kind == "check":
            return f"{{[{'x' if self.value else ' '}] {self.name}}}"
        if self.kind == "password":
            return f"{{{self.name}: (password)}}"
        if self.kind == "select" and not self.options:
            return f"{{{self.name}: (no choices offered right now)}}"
        if self.options:
            texts = [("*" if v == self.value else "") + (t or "(blank)") for v, t in self.options]
            if len(texts) > MAX_OPTIONS:
                now = next((t for v, t in self.options if v == self.value), "") or "(blank)"
                return f"{{{self.name}: *{now} | ... {len(texts)} choices, 'set {self.name} = ?' lists them}}"
            return f"{{{self.name}: {' | '.join(texts)}}}"
        value = self.value if len(self.value) < 300 else self.value[:300] + "..."
        return f"{{{self.name}: {value or '(empty)'}}}"


@dataclass(eq=False)
class Table:
    """A data table. Rows hold text; clickable cells keep their [Label]."""
    title: str
    head: list[str]
    rows: list[list[str]]

    def dicts(self) -> list[dict[str, str]]:
        """Rows as {column: text}, without the brackets around clickable cells."""
        return [dict(zip(self.head, (re.sub(r"\[([^\]]+?)(?:#\d+)?\]", r"\1", c) for c in r))) for r in self.rows]


class Page:
    """One loaded page: what it says, what can be filled in, what can be clicked."""

    def __init__(self, source: str, url: str, reader: "Reader"):
        self.source, self.url = re.sub(r"[\x00-\x08]", "", source), url  # those characters are used as marks below
        self.tree = parse(self.source)
        self.title = squash(self.tree.findtext(".//title"))
        self.actions: list[Action] = []
        self.fields: list[Field] = []
        self.tables: list[Table] = []
        self.notices: list[str] = []
        self.text = ""
        reader.read(self)

    def as_it_stands(self) -> str:
        """The page as HTML, with whatever has been filled in so far."""
        return LH.tostring(self.tree, encoding="unicode")

    def find_table(self, text: str = "") -> Table | None:
        """The first table whose title or column names mention `text`."""
        want = norm(text)
        for t in self.tables:
            if want in norm(" ".join([t.title, *t.head])):
                return t
        return None


class Reader:
    """Walks a page. Each kind of site subclasses this to say what is a button,
    what is hidden and what counts as page furniture."""

    furniture = "nav, footer, [role=navigation], [role=banner], [role=contentinfo]"

    def __init__(self, furniture: list[str] | None = None):
        if furniture:
            self.furniture = ", ".join([self.furniture, *furniture])

    # -- for subclasses

    def prepare(self, page: Page) -> None:
        """Change the tree before it is read."""

    def hidden(self, el) -> bool:
        if el.get("hidden") is not None or el.get("aria-hidden") == "true":
            return True
        style = re.sub(r"\s", "", (el.get("style") or "").lower())
        return "display:none" in style or "visibility:hidden" in style

    def click(self, el) -> dict | None:
        """What clicking this element sends, or None if it does nothing."""
        if el.tag == "a" and (href := (el.get("href") or "").strip()) and not href.startswith(("#", "javascript:")):
            return {"do": "open", "url": href}
        if el.tag == "button" or (el.tag == "input" and el.get("type", "").lower() in ("submit", "image", "button")):
            if el.get("type", "submit").lower() in ("submit", "image"):
                return {"do": "submit", "key": el.get("name", ""), "value": el.get("value", ""), "button": True}
        for code in (el.get("onclick") or "", el.get("href") or ""):
            if m := re.search(r"(?:location(?:\.href)?\s*=|window\.open\()\s*(['\"])(.+?)\1", code):
                return {"do": "open", "url": m[2]}
        return None

    def auto(self, el) -> dict | None:
        """What changing this field sends straight away, if anything."""
        return None

    def picture(self, img) -> str:
        """What a picture says. Status icons are often the only sign of open, closed or failed."""
        alt = squash(img.get("alt") or img.get("title"))
        return f"({alt})" if alt and len(alt) < 60 and (self.in_table or STATUS.search(alt)) else ""

    def quiet(self, label: str, how: dict) -> bool:
        """Buttons to leave out of the text."""
        return False

    def noise(self, line: str) -> bool:
        """Lines that say nothing useful on this kind of site."""
        return line in ("Go to top", "Back to top")

    def nameless(self, ident: str) -> str:
        """What to call a control that has no label anywhere."""
        return tidy(ident)

    def is_heading(self, el) -> bool:
        return bool(re.fullmatch(r"h[1-6]|legend", el.tag)) or el.get("role") == "heading"

    def is_grid(self, table) -> bool:
        """Data table, or just layout? Layout tables are read like ordinary text."""
        rows = [r for r in table.iter("tr") if self._table_of(r) is table]
        if any(self._table_of(h) is table for h in table.iter("th")):
            return len(rows) > 1
        if len(rows) < 3 or next(table.iterdescendants("table"), None) is not None:
            return False
        widths = Counter(sum(1 for c in r if c.tag == "td" and squash(c.text_content())) for r in rows)
        width, count = widths.most_common(1)[0]
        return width >= 3 and count >= 0.7 * len(rows)

    # -- reading

    def read(self, page: Page) -> None:
        self.page = page
        self.menu = self.in_table = 0
        self.prepare(page)
        tree = page.tree
        self.labels = {}
        for lab in tree.iter("label"):
            if lab.get("for") and squash(lab.text_content()):
                self.labels.setdefault(lab.get("for"), squash(lab.text_content()).rstrip(" :*"))
        try:
            self.extra = set(tree.cssselect(self.furniture))
        except Exception:
            self.extra = set()
        body = tree.find("body")
        said = self.messages(page)
        lines = said + self._lines(body if body is not None else tree)
        self._name(page.actions), self._name(page.fields)
        marks = {f"\x01{i}\x02": f"[{a.name}]" for i, a in enumerate(page.actions)}
        marks |= {f"\x03{i}\x02": f.shown() for i, f in enumerate(page.fields)}

        def fill(s: str) -> str:
            s = re.sub(r"[\x01\x03]\d+\x02", lambda m: marks[m[0]], s)
            return re.sub(r"(?:^|(?<=[|] ))([^|{}\[\]]{1,60}?)\s*[:*]*\s*(?=\{\1(?:#\d+)?: )", "", s)

        out: list[str] = []
        for line in lines:
            if line.startswith("\t"):  # a table row
                done = fill(line[1:])
            else:
                done = re.sub(r"(?:\s*\|\s*){2,}", " | ", squash(fill(line))).strip("| ")
                done = re.sub(r" \| (?=[|\]])|(?<=\[)\| ", "", done)
            for mark in re.findall(r"[\x01\x03]\d+\x02", line):
                (page.actions if mark[0] == "\x01" else page.fields)[int(mark[1:-1])].line = done
            if done.strip("|- ") and not self.noise(done) and (not out or out[-1] != done):
                out.append(done)
        page.actions = [a for a in page.actions if a.line != "(same)"]
        for t in page.tables:
            t.title, t.head = fill(t.title), [fill(h) for h in t.head]
            t.rows = [[fill(c) for c in r] for r in t.rows]
        if not any(line[:1] != "!" for line in out) and body is not None and (raw := squash(words(body))):
            out.append(f"(No readable content was found. Everything on the page, unsorted: {raw[:1500]})")  # never answer with nothing
        page.text = "\n".join(out)
        page.menu = self.menu
        del self.page

    def messages(self, page: Page) -> list[str]:
        """Messages the page would pop up as soon as it loads, as "! text" lines."""
        found = []
        for s in page.tree.iter("script"):
            code = s.text or ""
            if len(code) < 3000 and not re.search(r"\bfunction\b|\bcatch\b", code.split("alert(")[0]):
                found += [squash(m[2].replace("\\n", " ").replace("\\'", "'")) for m in re.finditer(r"\balert\(\s*(['\"])(.*?)(?<!\\)\1", code, re.S)]
        page.notices += [f for f in dict.fromkeys(found) if f]
        return [f"! {n}" for n in page.notices]

    @staticmethod
    def _name(items) -> None:
        """Give every item a unique name: Label, or Label#1, Label#2 when repeated."""
        items = [i for i in items if i.line != "(same)"]
        items.sort(key=lambda i: i.line == "(menu)")  # helpers left out of the text are numbered last
        total, seen = Counter(norm(i.label) for i in items if i.line != "(menu)"), Counter()
        for i in items:
            if i.line == "(menu)" and not total[norm(i.label)]:
                i.name = i.label
                continue
            key = norm(i.label)
            seen[key] += 1
            i.name = f"{i.label}#{seen[key]}" if total[key] > 1 else i.label

    @staticmethod
    def _table_of(el):
        return next(el.iterancestors("table"), None)

    def _lines(self, el) -> list[str]:
        """The element as lines of text, with a mark wherever something is clickable or fillable."""
        lines, now = [], []

        def flush():
            text = SPACES.sub(" ", "".join(now))
            if text.strip():
                lines.append(text)
            now.clear()

        now.append(el.text or "")
        for child in el:
            if isinstance(child.tag, str) and child.tag not in SKIP and not self.hidden(child):
                if child in self.extra:
                    self.menu += self._count_menu(child)
                elif child.tag == "br":
                    flush()
                elif child.tag == "img":
                    now.append(f" {self.picture(child)} ")
                elif (mark := self._control(child)) is not None:
                    now.append(f" {mark} ")
                elif child.tag == "table" and self.is_grid(child):
                    flush()
                    lines += self._grid(child)
                elif child.tag == "tr":
                    flush()
                    lines += self._row(child)
                else:
                    inner = self._lines(child)
                    if self.is_heading(child) and len(inner) == 1 and inner[0].strip("\x01\x02\x03 0123456789"):
                        flush()
                        lines.append("## " + inner[0].strip())
                    elif child.tag in BLOCK or len(inner) > 1:
                        flush()
                        lines += [("- " + i.strip() if child.tag == "li" and n == 0 and not i.startswith("- ") else i) for n, i in enumerate(inner)]
                    else:
                        now.append(inner[0] if inner else " ")
            now.append(child.tail or "")
        flush()
        return lines

    def _row(self, row) -> list[str]:
        """A layout row: cells that are one line each are joined, others stay stacked."""
        cells = [self._lines(c) for c in row if isinstance(c.tag, str) and not self.hidden(c)]
        cells = [c for c in cells if c]
        if all(len(c) == 1 for c in cells):
            return [" | ".join(c[0].strip() for c in cells)] if cells else []
        return [line for c in cells for line in c]

    # -- data tables. While a table is being read, \x01n\x02 stands for button n and
    # \x03n\x02 for field n; the final names are filled in at the end of read().

    def _grid(self, table) -> list[str]:
        rows = [r for r in table.iter("tr") if self._table_of(r) is table and not self.hidden(r)]
        self.in_table += 1
        cells = [[" ".join(line.strip() for line in self._lines(c)) for c in r if c.tag in ("td", "th")] for r in rows]
        self.in_table -= 1
        cells = [[re.sub(r"\(([^()]+)\) \1(?!\w)", r"\1", c) for c in row] for row in cells]  # an icon next to the same word
        self._row_buttons(rows, cells)
        self._stretch(rows, cells)
        title, head, body, notes = self._split(rows, cells)
        head = self._plain_head(head)
        self._name_by_column(head, body)
        head, body = self._trim(head, body)
        self.page.tables.append(Table(title or squash(table.findtext("caption") or table.get("summary")), head, body))
        out = [f"## {title}"] if title else []
        out.append(f"\t| {' | '.join(head)} |   ({len(body)} row{'s' * (len(body) != 1)})")
        return out + ["\t| " + " | ".join(r) + " |" for r in body] + notes

    def _row_buttons(self, rows, cells) -> None:
        """One button per row is enough, whether the row itself is clickable or every
        cell in it does the same thing."""
        actions = self.page.actions
        for r, row in zip(rows, cells):
            marks = [int(m) for c in row for m in re.findall(r"\x01(\d+)\x02", c)]
            if not marks and (how := self.click(r)) and (at := next((i for i, c in enumerate(row) if squash(c)), None)) is not None:
                actions.append(Action(squash(row[at])[:90], how, r))
                row[at] = f"\x01{len(actions) - 1}\x02"
            elif len(marks) > 1 and all(actions[m].how == actions[marks[0]].how for m in marks):
                for m in marks[1:]:
                    row[:] = [c.replace(f"\x01{m}\x02", actions[m].label) for c in row]
                    actions[m].line = "(same)"

    @staticmethod
    def _stretch(rows, cells) -> None:
        """A cell that runs over several rows leaves gaps in the rows below, which
        would shift their columns. Fill the gaps with a ditto mark."""
        open_until: dict[int, int] = {}  # column -> last row it covers
        for n, (r, row) in enumerate(zip(rows, cells)):
            tags, at = [c for c in r if c.tag in ("td", "th")], 0
            for tag in tags:
                while open_until.get(at, -1) >= n:
                    row.insert(at, '"')
                    at += 1
                span = tag.get("rowspan") or "1"
                if span.isdigit() and int(span) > 1:
                    open_until[at] = n + int(span) - 1
                at += 1
            while open_until.get(at, -1) >= n:
                row.insert(at, '"')
                at += 1

    def _split(self, rows, cells) -> tuple[str, list[str], list[list[str]], list[str]]:
        """Tell title, column names, data and remarks (a pager, "no records") apart."""
        widest = max(map(len, cells), default=0)
        title, head, body, notes = "", [], [], []
        for r, row in zip(rows, cells):
            filled = [c for c in row if squash(c)]
            tags = [c for c in r if c.tag in ("td", "th")]
            names = sum(c.tag == "th" for c in tags) > len(tags) / 2
            if not filled:
                continue
            if len(filled) == 1 and len(row) < widest:  # one cell across the whole width
                if head or body:
                    notes.append(filled[0])
                else:
                    title = filled[0]
            elif names and not head:
                for c, tag in zip(row, tags):
                    span = tag.get("colspan") or "1"
                    head += [c] + [""] * (int(span) - 1 if span.isdigit() else 0)
            elif not names:
                body.append(row)
        return title, head, body, notes

    def _plain_head(self, head: list[str]) -> list[str]:
        """A clickable column name sorts the table: worth keeping, not worth showing."""
        out = []
        for h in head:
            for m in re.findall(r"\x01(\d+)\x02", h):
                a = self.page.actions[int(m)]
                h = h.replace(f"\x01{m}\x02", a.label)
                a.label, a.line = f"sort by {a.label}", "(menu)"
            out.append(squash(h))
        return out

    def _name_by_column(self, head, body) -> None:
        """A tick box or input without a label is named after its column."""
        for row in body:
            for name, c in zip(head, row):
                for m in re.findall(r"\x03(\d+)\x02", c):
                    if name and (f := self.page.fields[int(m)]).guessed:
                        f.label, f.guessed = name, False

    @staticmethod
    def _trim(head, body) -> tuple[list[str], list[list[str]]]:
        """Drop what only repeats: "Units: 9" under Units, placeholder rows, row counters, empty columns."""
        width = max([len(head), *map(len, body)], default=0)
        head = head + [""] * (width - len(head))
        head = [f"{h} ({head[:i].count(h) + 1})" if h and h in head[:i] else h for i, h in enumerate(head)]
        body = [[re.sub(rf"^{re.escape(h)}\s*:\s*", "", squash(c)) if h else squash(c) for h, c in zip(head, r + [""] * (width - len(r)))] for r in body]
        counter = re.compile(r"(row )?\d+", re.I)
        body = [r for r in body if any(c and norm(c) != norm(h) and not counter.fullmatch(c) for h, c in zip(head, r))]

        def useful(i: int) -> bool:
            column = [r[i] for r in body]
            if not head[i] and column == [f"{'Row ' if c.lower().startswith('row') else ''}{n + 1}" for n, c in enumerate(column)]:
                return False
            return bool(head[i]) or any(column)

        keep = [i for i in range(width) if useful(i)]
        return [head[i] or f"col{i + 1}" for i in keep], [[r[i] for i in keep] for r in body]

    def _count_menu(self, el) -> int:
        """Page furniture is left out of the text, but its links stay clickable."""
        n = 0
        for a in el.iter("a", "button"):
            if (how := self.click(a)) and (label := self._label(a)):
                self.page.actions.append(Action(label, how, a, line="(menu)"))
                n += 1
        return n

    # -- things to click and fill in

    def _label(self, el) -> str:
        text = squash(words(el)) if el.tag not in ("input", "select", "textarea") else ""
        if not text and el.tag == "input":
            text = squash(el.get("value")) or squash(el.get("alt"))
        img = el.find(".//img") if el.tag != "input" else None
        text = text or squash(el.get("aria-label")) or squash(el.get("title")) or (squash(img.get("alt") or img.get("title")) if img is not None else "")
        if not text and (icon := re.search(r"\bfa-(?!lg|xs|sm|fw|\dx|solid|regular)([a-z][a-z-]+)", " ".join(i.get("class") or "" for i in el.iter() if isinstance(i.tag, str)))):
            text = icon[1]  # an icon-only button: name it after its icon
        text = text or self.nameless(squash(el.get("name") or el.get("id")))
        return text if len(text) <= 90 else text[:87] + "..."

    def _field_label(self, el) -> str:
        ident = el.get("id") or el.get("name") or ""
        for text in (self.labels.get(ident), el.get("aria-label"), el.get("placeholder"), el.get("title")):
            if squash(text):
                return squash(text).rstrip(" :*")
        near = el  # the text just before it, in the same row or block
        for _ in range(4):
            prev = near.getprevious()
            while prev is not None:
                if any(c.get("type") != "hidden" for c in prev.iter("input", "select", "textarea") if isinstance(prev.tag, str)) and not squash(prev.tail):
                    return self.nameless(ident)  # text further back belongs to that other field
                if isinstance(prev.tag, str) and prev.tag not in SKIP and not self.hidden(prev):
                    text = squash(prev.tail) or squash(words(prev) if prev.tag not in ("select", "textarea") else "")
                    if text and len(text) < 60:
                        return text.rstrip(" :*")
                prev = prev.getprevious()
            near = near.getparent()
            if near is None or near.tag in ("tr", "form", "body"):
                break
            if squash(near.text) and len(squash(near.text)) < 60:
                return squash(near.text).rstrip(" :*")
        return self.nameless(ident)

    def _control(self, el) -> str | None:
        """Register a field or an action and return its mark, or None for ordinary elements."""
        page, kind = self.page, el.get("type", "").lower()
        if el.tag == "input" and kind == "hidden":
            return ""
        if el.tag == "label" and el.get("for") and (target := page.tree.get_element_by_id(el.get("for"), None)) is not None:
            if target.tag in ("input", "select", "textarea") and target.get("type", "").lower() != "hidden" and not self.hidden(target):
                return ""  # printed together with its field
        if el.tag in ("select", "textarea") or (el.tag == "input" and kind in TEXT_INPUTS | {"checkbox", "radio"}):
            return self._add_field(el, kind)
        if how := self.click(el):
            inner = [c for c in el.iterdescendants("input", "select", "textarea") if c.get("type", "").lower() != "hidden"]
            others = [h for c in el.iterdescendants() if isinstance(c.tag, str) and (h := self.click(c)) and h != how]
            if inner or others:
                return None  # a clickable box around real controls: read what is inside
            label = self._label(el) or "(unnamed)"
            if self.quiet(label, how):  # works if asked for, but is not worth a mention
                page.actions.append(Action(label, how, el, line="(menu)"))
                return ""
            page.actions.append(Action(label, how, el))
            return f"\x01{len(page.actions) - 1}\x02"
        return None

    def _add_field(self, el, kind: str) -> str:
        page, key = self.page, el.get("name") or el.get("id") or ""
        if kind == "radio":
            row = next(el.iterancestors("tr"), None)
            says = squash(words(row)) if row is not None and len(list(row.iter("input"))) < 4 else ""
            text = self.labels.get(el.get("id")) or squash(el.tail) or squash(el.get("aria-label") or el.get("title")) or (says if len(says) < 140 else "") or el.get("value", "")
            group = next((f for f in page.fields if f.kind == "radio" and f.key == key), None)
            if group is None:
                page.fields.append(group := Field(self._group_label(el), key, "radio", auto=self.auto(el), el=el))
            group.options.append((el.get("value", "on"), text))
            if el.get("checked") is not None:
                group.value = el.get("value", "on")
            if len(group.options) > 1:
                return ""  # its choices are printed together with the first one
            return f"\x03{page.fields.index(group)}\x02"
        f = Field("", key, kind or "text", auto=self.auto(el), el=el, readonly=el.get("readonly") is not None or el.get("disabled") is not None)
        if el.tag == "select":
            f.kind = "select"
            f.options = [(o.get("value", squash(o.text_content())), squash(o.text_content())) for o in el.iter("option")]
            chosen = [o for o in el.iter("option") if o.get("selected") is not None] or list(el.iter("option"))[:1]
            f.value = chosen[-1].get("value", squash(chosen[-1].text_content())) if chosen else ""
        elif kind == "checkbox":
            f.kind, f.value = "check", (el.get("value") or "on") if el.get("checked") is not None else ""
        elif kind in ("file", "password"):
            f.value = ""
        else:
            f.kind, f.value = "text", el.get("value", "") if el.tag == "input" else (el.text_content() or "").strip()
        f.label = self._field_label(el) if f.kind != "check" else (self.labels.get(el.get("id", "")) or squash(el.tail) or self._field_label(el))
        f.guessed = f.label == self.nameless(el.get("id") or el.get("name") or "")
        page.fields.append(f)
        return f"\x03{len(page.fields) - 1}\x02"

    def _group_label(self, el) -> str:
        """Radio buttons: the title of their box, or simply "Select"."""
        box = next(el.iterancestors("fieldset"), None)
        return (squash(box.findtext("legend")) if box is not None else "") or "Select"
