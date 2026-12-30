import pytest

from bits.core import Problem
from bits.recipe import describe, load_recipes


@pytest.fixture
def cook(world, tmp_path, monkeypatch):
    folder = tmp_path / "recipes"
    folder.mkdir()
    monkeypatch.setattr("bits.core.load_recipes", lambda: load_recipes(folder))
    return world, lambda name, code: (folder / f"{name}.py").write_text("from bits.recipe import recipe\n" + code)


def test_the_shipped_recipes_load():
    good, bad = load_recipes()
    assert not bad and {"attendance", "dues", "grades", "timetable"} <= set(good)
    assert describe(good["timetable"], {"erp", "swd"}).startswith("timetable(week='')")


def test_write_run_break_and_fix_without_a_restart(cook):
    world, write = cook
    write("kinds", "@recipe\ndef kinds(swd, how='all'):\n    'Certificate types.'\n    return swd.open('Certificates').field('CERTIFICATE').options\n")
    assert "Vacation" in world.run("kinds") and "kinds(how='all'): Certificate types." in world.run()
    write("kinds", "@recipe\ndef kinds(swd:\n")
    assert "kinds.py is broken: SyntaxError" in world.run("kinds")
    write("kinds", "@recipe\ndef kinds(swd):\n    return [{'a': 1, 'b': 2}]\n")
    assert world.run("kinds") == "| a | b |\n| 1 | 2 |"


def test_a_recipe_cannot_slip_past_the_guard(cook):
    world, write = cook
    write("get", "@recipe\ndef get(swd):\n    return swd.open('Certificates').click('APPLY')\n")
    assert "HELD BACK: [APPLY]" in world.run("get") and world.fake["swd"].applied == []
    world.commit("APPLY")
    assert world.fake["swd"].applied == ["Bonafide"]


def test_recipes_leave_the_users_page_alone(cook):
    world, write = cook
    write("look", "@recipe\ndef look(swd):\n    swd.open_all('Certificates', 'Main')\n    return 'done'\n")
    world.open("Leave")
    world.run("look")
    assert "{Kind: " in world.open() and len(world.live) == 1


def test_wrong_options_are_explained(cook):
    world, write = cook
    write("one", "@recipe\ndef one(erp, term=''):\n    'x'\n")
    with pytest.raises(Problem, match="no option semester"):
        world.run("one", {"semester": 1})
