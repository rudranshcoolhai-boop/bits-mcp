# bits-mcp

BITS Pilani's **ERP** and **SWD** sites without their interfaces. It reads any page as short text and presses any button with one call, either from your terminal or from an MCP client. It uses plain web requests, not screenshots or browser automation. Firefox is only used for signing in.

> Unofficial. Not made, endorsed or supported by BITS Pilani. Use it only with your own account.

```
$ uv run bits open "View Grades"
$ uv run bits run attendance
$ uv run bits find registration
```

## Set up

You need **Linux**, **Firefox** and [**uv**](https://docs.astral.sh/uv/getting-started/installation/). uv fetches Python 3.12 or newer if you don't have it.

**1. Get the code**

```bash
git clone https://github.com/rudranshcoolhai-boop/bits-mcp.git
```

```bash
cd bits-mcp
```

```bash
uv sync
```

**2. Sign in**

```bash
uv run bits login
```

A Firefox window opens and you sign in yourself: Google for the ERP, then your username, password and the small sum for SWD. The window closes by itself when it has worked. For one site only, use `uv run bits login erp` or `uv run bits login swd`.

**3. Try it**

```bash
uv run bits find
```

```bash
uv run bits run timetable
```

**4. Add it to an MCP client (optional)**

Put this in your client's MCP settings, with the full path to the folder you cloned:

```json
{
  "mcpServers": {
    "bits": {
      "command": "uv",
      "args": ["run", "--directory", "/full/path/to/bits-mcp", "bits", "serve"]
    }
  }
}
```

If your client asks before running tools, keep `commit` on "ask every time". It is the only tool that can change something.

## Using it

| Command | What it does |
| --- | --- |
| `bits find [words]` | Lists pages and recipes, or searches them. New pages are marked NEW |
| `bits open PAGE --do "click X"` | Opens a page and takes steps on it |
| `bits do "set Term = 1262"` | Carries on with the last page |
| `bits commit "Finish Enrolling"` | Presses a button that was held back |
| `bits run [recipe]` | Runs a shortcut: `attendance`, `grades`, `dues`, `timetable` |

Type `uv run` in front of each. What a page prints is what you type back: `[Weekly Schedule]` becomes `click Weekly Schedule`, and `{Term: 1261}` becomes `set Term = 1262`.

## Safety

- Anything that submits, saves, enrols, drops or applies is **held back** until you confirm it with `commit`.
- It never makes a payment and never signs you out.
- It never asks for, sees or stores your password, and it does not solve the SWD sum for you.

## Your data

- Everything runs on your computer. The tool talks only to the two BITS sites, plus public DNS when the campus address does not work.
- Open pages and site sessions are kept in memory (`/run/user/...`) and are gone when you log out.
- The sign-in window has its own Firefox profile in `~/.local/state/bits-mcp`. It stays signed in to your BITS Google account so the ERP can renew. Delete that folder to forget everything.
- Files you ask for are saved in `~/Downloads/bits`.
- If you connect an MCP client, that client receives the text of the pages it opens.

## If something goes wrong

- **"Not signed in":** run `uv run bits login` again. The ERP renews by itself for a while. SWD needs you each time its session ends.
- **SWD does not open in your normal browser:** Docker may be using the same 172.18.x.x addresses as the campus network. This tool works around that by itself.
- **Your MCP client says the server timed out:** run `uv sync` in the folder once, then reconnect. The first start has to download packages.

## Status

Reading pages has been tested against both real sites. Course registration was closed while this was written, so those steps have only been tested against a stand-in. Check carefully what is about to be sent the first time you use them.

## Adding things

Shortcuts are small Python files in `recipes/`, and each website is one file in `sites/`. [DEVELOPING.md](DEVELOPING.md) explains how everything works. Run the tests with `uv run pytest`. They need no account and no network.
