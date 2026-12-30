from bits.recipe import recipe


@recipe
def grades(erp):
    """Every course with units, grade and status, and the GPA."""
    history, record = erp.open_all("Course History", "View Grades")
    lines = record.text.split("\n")
    gpa = [f"{a.strip('- []')}: {b}" for a, b in zip(lines, lines[1:]) if "GPA" in a]
    return {"GPA": ", ".join(gpa), "Courses": history.table("Class")}
