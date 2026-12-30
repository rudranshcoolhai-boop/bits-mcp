import re

from bits.recipe import recipe


@recipe
def timetable(erp, week=""):
    """My classes by day with time and room. week: any date in it, like 14/09/2026; empty = this week."""
    page = erp.open("My Weekly Schedule")
    if week:
        page.set("Show Week of", week).click("Refresh Calendar#1")
    rows = page.table("Time").dicts()
    out = []
    for day in [d for d in rows[0] if d != "Time"]:
        for cell in (r[day] for r in rows):
            # "CS F111 - P1 Laboratory 8:00AM - 9:50AM MAIN BUILDING 1234"
            if m := re.match(r"(.+?) - (\w+) (.+?) (\d+:\d+[AP]M - \d+:\d+[AP]M) ?(.*)", cell):
                out.append({"Day": day, "Time": m[4], "Course": m[1], "Section": m[2], "Type": m[3], "Room": m[5]})
    return out or "No classes in that week."
