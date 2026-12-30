# Developing bits-mcp

An MCP server that drives BITS Pilani's ERP (PeopleSoft) and SWD (ASP.NET) with plain web requests. No browser, no screenshots. Any page becomes short text; any button is one call.

## Using it

    open("View Grades")
    open("Attendance View Student", do=["click Look up Semester", "click 1166"])
    open(["View Grades", "swd:Dues"])         # loaded together
    find("transcript")                        # names of pages and recipes
    run("timetable", {"week": "14/09/2026"})

What a page prints is what you type back: `[Weekly Schedule]` -> `click Weekly Schedule`, `{Term: 1261}` -> `set Term = 1262`. Repeated names get numbers (`View#2`), or point at a line: `click View @ CS F111`. `set Field = ?` lists every choice of a long list. `back` leaves a dialog.

`HELD BACK` means the click would change something. Whoever is using the tool has to see what it does and what the form contains, and say yes, before `commit`. A yes covers one press with exactly those values.

From a terminal: `uv run bits find`, `uv run bits open "View Grades"`, `uv run bits do "click X"`, `uv run bits look forms`.

## Rules that do not bend

- Never ask for, type or store a password, and never solve the SWD captcha. `login()` opens a window and the user signs in there.
- Never pay anything.
- Never loosen `bits/guard.py` or add to `safe` just to get past a held-back button. Add to `safe` only when you have seen that the button merely shows something.
- Forms are never re-sent automatically. If a send fails halfway, open the page again and look.
- Be gentle with the servers: at most 5 requests at once, no polling loops, no registration sniping.
- Real pages contain the user's private data. Do not copy them into the repository. Tests use made-up data (`tests/fakes.py`).

## Where things are

| File | What it does |
| --- | --- |
| `recipes/*.py` | Shortcuts for jobs that come up again. **Most new features belong here.** |
| `sites/*.toml` | One file per website: address, sign-in, repeated page parts to hide, harmless buttons |
| `bits/page.py` | HTML -> text, buttons, fields, tables. Knows no particular page |
| `bits/kinds/` | How a family of sites works: `base` (links and forms), `peoplesoft` (ERP), `webforms` (SWD) |
| `bits/guard.py` | Which clicks are held back |
| `bits/core.py` | The commands: open, find, commit, run, look, login |
| `bits/session.py` | The sign-in window and its Firefox profile |
| `bits/net.py` | Connections, including the way around Docker's 172.18.x.x range |
| `bits/server.py`, `worker.py` | MCP front and the process that does the work |

No restarts are needed: recipes are read on every call, and the worker restarts itself when a file in `bits/` or `sites/` changes. Open pages survive that. Only changes to `server.py` (tool names and descriptions) need the MCP client to reconnect.

## Adding things

**A new page on a site: nothing to do.** Menus are re-read daily and whenever a name is unknown. New pages are marked NEW.

**A shortcut**: a file in `recipes/`. Try the steps with `open` first, then write them down:

```python
from bits.recipe import recipe

@recipe
def fee_status(erp, swd, term=""):
    """One line saying what it returns, shown in find() and run()."""
    page = erp.open("Account Inquiry")          # or erp.open_all("A", "B") to load together
    page.click("...").set("Term", term)         # both return the page
    rows = page.table("Total Due").dicts()      # table found by a word in its title or columns
    return rows                                 # text, dict, list of dicts, a table, or a page
```

Parameters named after sites get the site, the others are options. Check totals against the page: a wrong number is worse than none. Clicks that change something stop inside recipes too.

**A page that reads badly**: compare `look("html", grep="...")` with what `open` printed. Fix the general rule in `page.py` or in the kind's reader, never a special case for one page, and add a small HTML example to `tests/test_parts.py`.

**Another website**: a new `.toml` in `sites/`. For another PeopleSoft (BITS also has hcm.erp and fsm.erp) copy `erp.toml` and change the address, `site` and `portal`. For anything made of ordinary links and forms use `kind = "forms"`.

**A new Python package**: `uv add NAME` here. Commit `pyproject.toml` and `uv.lock` together.

**Always** run `uv run pytest` afterwards. It works offline and takes a few seconds.

## How the ERP works

PeopleTools 8.58, Campus Solutions 9.0. Both the old "classic" pages and the newer "fluid" ones behave the same underneath:

- A page is `/psc/sisprd_N/EMPLOYEE/SA/c/MENU.COMPONENT.GBL`. `N` is a workspace on the server; each open page has its own (21 and up, 19 is for reading menus). `/psp/` is the same page inside a frame, so the tool always asks for `/psc/`.
- Every button posts the whole form with `ICAction=<name>`. `ICStateNum` must be the latest, so a page can only be used by one conversation at a time. `ICAJAX=0` returns a complete page, dialogs included.
- Send what a browser sends. The text of unpressed buttons makes the server complain about field lengths, and some pages fail without a `Referer`.
- Tick boxes have a hidden twin, `NAME$chk`, or `NAME$chk$3` in row 3.
- Message boxes are inside a script: `addMsg("...")`. They become `!` lines.
- Reports open through `window.open('...pdf')` on the next page. They become `[Open X.pdf]`.
- Useful endings: `$prompt` look-up, `$srt` sort, `$hviewall` all rows, `$htab` all columns, `#ICCancel` leave a dialog, `#ICSave` save.
- Sessions end after 45 idle minutes and renew by themselves through the user's Google sign-in, in about 10 seconds.

### Registration

Enrolment was closed when this was written (December 2026), so the live steps have not been seen. They are the standard PeopleSoft ones and are played through in `tests/test_erp.py`:

1. `Enrollment: Add Classes`: choose the term, `Continue`
2. `set Enter Class Nbr = 1234`, `click enter`, or `Search`, then `Select Class`, `Next`
3. `Proceed to Step 2 of 3`: the review page, free to open
4. `Finish Enrolling`: held back. The result page says Success or Error for each class

Dropping: `Enrollment: Drop Classes`, `tick Select @ CS F111`, `Drop Selected Classes`, `Finish Dropping`. Classes in the cart are **not** registered until step 4.

When registration opens, walk through it once and correct this section. Oracle's own guide for this version: https://docs.oracle.com/cd/E56917_01/cs9pbr4/eng/cs/lsss/

## How SWD works

ASP.NET WebForms on one form per page. `__VIEWSTATE` and `__EVENTVALIDATION` go back untouched, links post through `__doPostBack`. Buttons often act at once and some add a charge to the mess bill (yoga, duplicate ID card), which is why every unknown button here is held back. Sign-in needs the user each time.

On campus its address is a private one in 172.18.x.x. Docker often claims 172.18.0.0/16 for itself, and then a normal browser on that laptop cannot open SWD at all; `net.dial` goes through the real network card instead.
