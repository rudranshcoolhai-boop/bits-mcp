from bits.recipe import recipe


@recipe
def attendance(erp, semester=""):
    """Classes attended and held per course, lowest first. semester: like "First Semester 2026-2027"; empty = the latest that has data."""
    page = erp.open("Attendance View Student").click("Look up Semester")
    terms = page.table("Semester").dicts()  # newest first
    wanted = [t for t in terms if semester.lower() in t["Description"].lower()][: 1 if semester else 4]
    if not wanted:
        return f"No semester called {semester!r}. Newest: " + ", ".join(t["Description"] for t in terms[:6])
    for n, term in enumerate(wanted):
        if n:
            page.click("Look up Semester")
        page.click(term["Semester"])
        rows = [r for r in page.table("Course Name").dicts() if r["Course Name"] and r.get("Registered Course/ Not Registered Course") == "Registered Course"]
        if rows:
            break
    else:
        return "No attendance recorded for " + ", ".join(t["Description"] for t in wanted)
    page.click("Show all columns")
    out = []
    for r in page.table("Course Name").dicts():
        if r["Registered Course/ Not Registered Course"] != "Registered Course":
            continue
        held = [v for k, v in r.items() if "held" in k.lower()][-1]  # one column per month, the total comes last
        out.append({"Course": r["Course Name"], "Section": r["Class Section"], "Attended": r["Sum of Total classes Attended"], "Held": held,
                    "Percent": r["Overall Attendance Percentage as on Date"]})
    out.sort(key=lambda r: float(r["Percent"] or 0))
    return {"Semester": term["Description"], "Attendance": out}
