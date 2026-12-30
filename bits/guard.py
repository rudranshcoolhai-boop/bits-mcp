"""Which clicks change something for real.

Reading, searching, sorting and moving between pages run freely. Anything that
submits, saves, enrols, drops or applies is held back and has to go through
`commit`, a separate tool, so the MCP client's own permission prompt shows the
user what is about to happen. A button nobody has classified is held back too. If it turns
out to be harmless, add it to `safe` in the site's .toml.

Payments and signing out are never done here.
"""
from __future__ import annotations

import re

CHANGES = re.compile(
    r"\b(submit|save|enrol+|finish(ed)?|drop|swap|delete|remove|add|apply|confirm|accept|approve|reject|withdraw|cancel|send|book|register|"
    r"upload|attach|update|change|acknowledge|i agree|agree|allot|allocate|opt|proceed|generate|yes|post|reserve|purchase|buy|order|place|"
    r"exclude|include me|join|leave|raise|request|decline|revoke)\b", re.I)
SURE = re.compile(r"\b(submit|save|delete|remove|drop|confirm|finish|accept|decline|withdraw|exclude)\b", re.I)  # no reading word excuses these
READS = re.compile(
    r"\b(search|find|look ?up|view|see|show|list|filter|details?|history|status|sort|next|previous|prev|first|last|back|return|go|continue|"
    r"expand|collapse|print|download|report|refresh|clear|reset|select|tab|calendar|schedule|help|home|more|less|all|open|enter|ok|no|close)\b", re.I)
PAYS = re.compile(r"\b(pay|payment|checkout|billdesk|net ?banking|purchase)\b", re.I)
ACTS_AS_LINK = re.compile(r"\b(delete|remove|cancel|withdraw|drop|revoke)\b", re.I)
SIGNS_OUT = re.compile(r"\b(log|sign) ?(off|out)\b", re.I)
SIGN_OUT_URL = re.compile(r"(log|sign)[-_]?(off|out)\b|cmd=(logout|expire)", re.I)


def verdict(label: str, how: dict, asks: str = "", safe: tuple[str, ...] | list[str] = ()) -> str:
    """'free', 'commit', 'pay' or 'out' for one click.

    `asks` is a question the page would pop up. `how["button"]` says it is a real
    button that sends the form, rather than a link, a tab or an icon."""
    if SIGNS_OUT.search(label) or SIGN_OUT_URL.search(how.get("url", "")):
        return "out"
    if how.get("do") == "open":
        return "commit" if asks or (ACTS_AS_LINK.search(label) and not READS.search(label)) else "free"
    if PAYS.search(label) and not READS.search(label):
        return "pay"
    if asks:
        return "commit"
    if any(re.fullmatch(s, t, re.I) for s in safe for t in (label.strip(), how.get("action", ""), how.get("key", "")) if t):
        return "free"
    if SURE.search(label) or (CHANGES.search(label) and not READS.search(label)):
        return "commit"
    if how.get("button") and not READS.search(label):
        return "commit"  # nobody knows what it does: ask
    return "free"
