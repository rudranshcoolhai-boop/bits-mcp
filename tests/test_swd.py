import httpx2
import pytest

from bits.core import Problem
from bits.kinds.base import Stuck
from bits.net import NetError
from conftest import connect


def test_reading_and_choosing_is_free_but_applying_waits(world):
    swd = world.fake["swd"]
    out = world.open("Certificates")
    assert "{SELECT CERTIFICATE TYPE: *Bonafide | Vacation}" in out and "BITS - PILANI" not in out and "LogOff" not in out
    out = world.open(do=["set SELECT CERTIFICATE TYPE = vacation", "click APPLY"])
    assert "HELD BACK: [APPLY]" in out and "Bonafide | *Vacation" in out and swd.applied == []
    out = world.commit("APPLY")
    assert swd.applied == ["Vacation"] and "! Certificate request submitted." in out


def test_a_choice_that_reloads_the_page_does_so_by_itself(world):
    out = world.open("Leave", do=["set Kind = Medical"])
    assert "{Days: (empty)}" in out


def test_the_page_own_question_and_a_file(world, tmp_path):
    proof = tmp_path / "slip.pdf"
    proof.write_bytes(b"%PDF proof")
    out = world.open("Leave", do=["set Kind = Medical", "set Days = 2", f"set proof = {proof}", "click Send"])
    assert "The site itself asks: Send this leave request?" in out and world.fake["swd"].applied == []
    world.commit("Send")
    assert world.fake["swd"].applied == ["leave m 2"] and world.fake["swd"].uploads == [b"%PDF proof"]


def test_script_links_and_back(world):
    assert "No leave taken." in world.open("Leave", do=["click History"])


def test_never_signs_the_user_out(world):
    assert "LogOff" not in world.find()
    for attempt in ("click LogOff",):
        assert "sign the user out" in world.open("Certificates", do=[attempt])
    with pytest.raises(Stuck):
        world.open("swd:/Student/LogOff.aspx")
    assert not world.fake["swd"].logged_off


def test_wrong_names_get_a_useful_answer(world):
    out = world.open("Certificates", do=["click APLY"])
    assert "No button called 'APLY'" in out and "'APPLY'" in out
    out = world.open("Certificates", do=["set SELECT CERTIFICATE TYPE = Conduct"])
    assert "Choices: Bonafide | Vacation" in out


def test_forms_are_never_sent_twice_when_the_line_drops(world):
    sent = []

    def flaky(request):
        sent.append(request.method)
        if request.method == "POST":
            raise httpx2.RemoteProtocolError("Server disconnected")
        return world.fake["swd"](request)

    world.open("Certificates", do=["click APPLY"])
    world.sites["swd"].http.client = httpx2.Client(transport=httpx2.MockTransport(flaky))
    with pytest.raises(NetError, match="may or may not have arrived"):
        world.commit("APPLY")
    assert sent.count("POST") == 1


def test_reads_are_tried_again(world):
    fails = [1, 1]

    def flaky(request):
        if fails:
            fails.pop()
            raise httpx2.RemoteProtocolError("Server disconnected")
        return world.fake["swd"](request)

    world.sites["swd"].http.client = httpx2.Client(transport=httpx2.MockTransport(flaky))
    assert "WELCOME" in world.open("swd:home")


def test_a_file_is_saved_and_the_page_stays(world, tmp_path):
    fake = world.fake["swd"]

    def with_file(request):
        if str(request.url).endswith("receipt.pdf"):
            return httpx2.Response(200, content=b"%PDF-1", headers={"content-type": "application/pdf"})
        return fake.form("<div id='content'><a href='Files/receipt.pdf'>Fee receipt</a></div>", "Files", "x") if str(request.url).endswith("StudentHome.aspx") else fake(request)

    world.sites["swd"].http.client = httpx2.Client(transport=httpx2.MockTransport(with_file))
    out = world.open("swd:home", do=["click Fee receipt"])
    assert "Saved file:" in out and "[Fee receipt]" in out
    assert (tmp_path / "files" / "receipt.pdf").read_bytes() == b"%PDF-1"


def test_a_held_back_button_can_be_pressed_by_the_next_command(world):
    # the way `bits do "click APPLY"` and then `bits commit APPLY` work in a terminal
    swd = world.fake["swd"]
    assert "HELD BACK: [APPLY]" in world.open("Certificates", do=["set SELECT CERTIFICATE TYPE = vacation", "click APPLY"])
    world.keep()
    later = connect(world.fake)
    assert "Pressed [APPLY]" in later.commit("APPLY") and swd.applied == ["Vacation"]
    later.keep()
    with pytest.raises(Problem, match="Nothing with that name is waiting"):
        connect(world.fake).commit("APPLY")
    assert swd.applied == ["Vacation"]


@pytest.mark.parametrize("same_run", [True, False])
def test_a_yes_from_an_earlier_command_ends_when_the_form_changes(world, same_run):
    world.open("Certificates", do=["click APPLY"])
    if not same_run:
        world.keep()
        world = connect(world.fake)
    world.open(do=["set SELECT CERTIFICATE TYPE = vacation"])
    world.keep()
    with pytest.raises(Problem, match="Nothing with that name is waiting"):
        connect(world.fake).commit("APPLY")
    assert world.fake["swd"].applied == []


def test_only_the_button_that_was_held_back_can_follow(world):
    world.open("Certificates", do=["click APPLY"])
    world.keep()
    with pytest.raises(Problem, match="Nothing with that name is waiting"):
        connect(world.fake).commit("LogOff")
    assert not world.fake["swd"].logged_off
