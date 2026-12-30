import time

import pytest

from bits.core import Problem


def test_registration_from_start_to_finish(world):
    erp = world.fake["erp"]
    out = world.open("Enrollment: Add Classes")
    assert "FIRST SEMESTER 2030-2031" in out and "[Continue]" in out

    out = world.open(do=["set Select = SECOND SEMESTER", "click Continue"])
    assert erp.term == "1" and "{Enter Class Nbr: (empty)}" in out

    out = world.open(do=["set Enter Class Nbr = 1234", "click enter", "set Enter Class Nbr = 5678", "click enter"])
    assert "| CS F111-L1 (1234) | MoWe 9:00AM - 9:50AM | (Open) |" in out.replace("[Delete#1] | ", "")
    assert "(Closed)" in out

    # the review page is free to open, enrolling is not
    out = world.open(do=["click Proceed to Step 2 of 3", "click Finish Enrolling"])
    assert out.startswith("HELD BACK: [Finish Enrolling]") and erp.enrolled == []

    out = world.commit("Finish Enrolling")
    assert erp.enrolled == ["1234"]
    assert "Success: This class has been added" in out and "Error: Class is full." in out


def test_dropping_ticks_the_right_box_and_waits(world):
    erp = world.fake["erp"]
    erp.enrolled = ["1234", "4321"]
    out = world.open("Enrollment: Drop Classes", do=["tick Select @ PHY F110", "click Drop Selected Classes"])
    assert "HELD BACK" in out and "{[x] Select#2}" in out and erp.enrolled == ["1234", "4321"]
    assert "Dropped 4321" in world.commit("Drop Selected Classes")
    assert erp.enrolled == ["1234"]


def test_a_new_page_works_without_any_change_to_the_tool(world):
    assert "Elective Bidding" not in world.find("bidding")
    world.fake["erp"].new_page = True
    out = world.open("Elective Bidding")  # unknown name: the menus are read again by themselves
    assert "{Points: 10}" in out and "[Submit Bid]" in out
    assert "(NEW)" in world.find("bidding")
    assert "HELD BACK" in world.open(do=["set Points = 25", "click Submit Bid"])
    assert "BID_SUBMIT" not in world.fake["erp"].posts


def test_new_pages_are_noticed_once_a_day_without_asking(world):
    world.open("View My Exam Schedule")
    world.fake["erp"].new_page = True
    world.maps["erp"]["read"] -= 86400  # a day later
    world.open("View My Exam Schedule")
    for _ in range(100):
        if world._news:
            break
        time.sleep(0.02)
    out = world.open("View My Exam Schedule")
    assert "New on the site: erp:Registration > Elective Bidding." in out
    assert "New on the site" not in world.open("View My Exam Schedule")


def test_server_messages_are_always_shown(world):
    out = world.open("Enrollment: Add Classes", do=["set Select = FIRST", "click Continue", "set Enter Class Nbr = 9999", "click enter"])
    assert "! You have entered an invalid class number '9999'. (14640,8)" in out


def test_a_question_from_the_server_needs_a_yes(world):
    erp = world.fake["erp"]
    world.open("Enrollment: Add Classes", do=["set Select = FIRST", "click Continue", "set Enter Class Nbr = 1234", "click enter"])
    assert "HELD BACK: [Delete]" in world.open(do=["click Delete"])
    out = world.commit("Delete")
    assert "! Are you sure you want to delete this class? [Yes] [No]" in out
    assert "The site itself asks: Are you sure" in world.open(do=["click Yes"]) and erp.cart == ["1234"]
    world.commit("Yes")
    assert erp.cart == []


def test_commit_only_presses_what_was_held_back(world):
    with pytest.raises(Problem):
        world.commit("Finish Enrolling")
    world.open("Elective Bidding") if world.fake["erp"].new_page else None
    world.fake["erp"].new_page = True
    world.open("Elective Bidding", do=["click Submit Bid"])
    with pytest.raises(Problem):
        world.commit("Something else")


def test_a_yes_covers_exactly_what_was_shown(world):
    world.fake["erp"].new_page = True
    world.open("Elective Bidding", do=["set Points = 25", "click Submit Bid"])
    world.open(do=["set Points = 99"])  # changed after the user was asked
    with pytest.raises(Problem, match="no longer covers it"):
        world.commit("Submit Bid")
    assert "BID_SUBMIT" not in world.fake["erp"].posts


def test_menu_pages_hidden_from_the_tiles_are_found_too(world):
    assert "Menu > Self Service > View My Exam Schedule" in world.find("exam schedule")
    assert "no access to the exam schedule" in world.open("View My Exam Schedule")


def test_signed_out_says_what_to_do(world):
    world.open("View My Exam Schedule")
    world.fake["erp"].signed_in = False
    with pytest.raises(Problem, match=r"login\('erp'\)"):
        world.open("View My Exam Schedule")


def test_pages_know_where_they_came_from(world):
    world.open("View My Exam Schedule")
    assert world.fake["erp"].referers[-1]


def test_open_pages_survive_a_restart(world):
    from bits.core import Core

    world.open("Enrollment: Add Classes", do=["set Select = SECOND"])
    world.keep()
    again = Core()
    again.sites["erp"].http.client = world.sites["erp"].http.client
    assert "Enter Class Nbr" in again.open(do=["click Continue"]) and world.fake["erp"].term == "1"
