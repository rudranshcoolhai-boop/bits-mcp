"""The small parts on their own: safety rule, page reader, network route, Firefox files."""
import socket
import threading

import pytest

from bits import net
from bits.guard import verdict
from bits.kinds.peoplesoft import PeopleSoftReader
from bits.net import Http, NetError
from bits.page import Page, Reader
from bits.session import _matches, unpack_mozlz4

BUTTON, LINK, OPEN = {"do": "submit", "button": True}, {"do": "ps", "action": "X"}, {"do": "open", "url": "/x.aspx"}


@pytest.mark.parametrize("label, how, expected", [
    ("Exclude me from MESS", BUTTON, "commit"), ("APPLY", BUTTON, "commit"), ("Finish Enrolling", BUTTON, "commit"), ("Drop Selected Classes", BUTTON, "commit"),
    ("Save", BUTTON, "commit"), ("Delete", OPEN, "commit"), ("Enroll", LINK, "commit"), ("Something nobody has seen", BUTTON, "commit"),
    ("Search", BUTTON, "free"), ("Continue", BUTTON, "free"), ("enter", BUTTON, "free"), ("Weekly Schedule", LINK, "free"), ("Enrollment: Add Classes", OPEN, "free"),
    ("Make a Payment", BUTTON, "pay"), ("Pay Now", LINK, "pay"), ("LogOff", OPEN, "out"), ("Sign Out", LINK, "out"),
])
def test_what_is_held_back(label, how, expected):
    assert verdict(label, how) == expected


def test_a_site_can_name_harmless_buttons():
    assert verdict("GENERAL", BUTTON) == "commit" and verdict("GENERAL", BUTTON, safe=["GENERAL"]) == "free"
    assert verdict("GENERAL", BUTTON, asks="Sure?", safe=["GENERAL"]) == "commit"


def read(html: str, reader=None) -> Page:
    return Page(html, "https://x/", reader or Reader())


def test_text_looks_the_way_it_does_on_screen():
    page = read("<p><u>S</u>earch for <b>Classes</b></p>one</br>two<div style='display: none'>no</div><script>var a='no'</script><ul><li>a<li>b</ul>")
    assert page.text.split("\n") == ["Search for Classes", "one", "two", "- a", "- b"]


def test_repeated_names_are_numbered_and_found_by_their_line():
    page = read("<table><tr><th>Course</th><th></th></tr><tr><td>CS F111</td><td><a href='/1'>View</a></td></tr><tr><td>BIO F111</td><td><a href='/2'>View</a></td></tr></table>")
    assert [a.name for a in page.actions] == ["View#1", "View#2"]
    assert page.actions[1].line == "| BIO F111 | [View#2] |"
    assert page.find_table("course").dicts()[0] == {"Course": "CS F111", "col2": "View"}


def test_tables_say_what_matters_and_no_more():
    page = read("""<table><tr><td colspan=4>My Classes</td></tr><tr><th></th><th>Class</th><th>Units</th><th></th></tr>
        <tr><td>1</td><td>CS F111</td><td>Units: 4</td><td><img alt='Open'></td></tr><tr><td>2</td><td>MATH F111</td><td>Units: 3</td><td><img alt='Closed'></td></tr>
        <tr><td colspan=4>Page 1 of 1</td></tr></table>""")
    assert page.text.split("\n") == ["## My Classes", "| Class | Units | col4 |   (2 rows)", "| CS F111 | 4 | (Open) |", "| MATH F111 | 3 | (Closed) |", "Page 1 of 1"]


def test_a_class_over_two_hours_keeps_the_days_in_place():
    page = read("""<table><tr><th>Time</th><th>Mon</th><th>Tue</th></tr><tr><td>9:00</td><td rowspan=2>Lab</td><td>Maths</td></tr>
        <tr><td>10:00</td><td>Physics</td></tr><tr><td>11:00</td><td></td><td>Bio</td></tr></table>""")
    assert page.tables[0].rows == [["9:00", "Lab", "Maths"], ["10:00", '"', "Physics"], ["11:00", "", "Bio"]]


def test_unlabelled_boxes_take_their_column_name():
    page = read("<table><tr><th>Select</th><th>Class</th></tr><tr><td><input type=checkbox name='X$0' value=Y></td><td>CS F111</td></tr><tr><td><input type=checkbox name='X$1' value=Y></td><td>BIO F111</td></tr></table>")
    assert [f.name for f in page.fields] == ["Select#1", "Select#2"]


def test_popups_are_shown():
    assert read("<script>alert('Session\\'s over\\nbye');</script>hi").text.split("\n") == ["! Session's over bye", "hi"]
    assert "!" not in read("<script>try{x()}catch(e){alert('script error '+e)}</script>hi").text


def test_erp_labels_find_their_values_in_other_rows():
    page = read("<table><tr><td><div id='win0divTERMlbl'><span>Term:</span></div></td><td><div id='win0divIDlbl'><span>ID</span></div></td></tr>"
                "<tr><td><div id='win0divTERM'><span>1262</span></div></td><td><div id='win0divID'><span>42</span></div></td></tr></table>", PeopleSoftReader())
    assert page.text == "Term: 1262 | ID: 42"


def test_box_titles_are_hidden_but_never_the_box():
    page = read("<table class='PAGROUPBOXLABELINVISIBLE'><tr><td class='PAGROUPBOXLABELINVISIBLE'>Group Box</td></tr><tr><td>You have no advisor.</td></tr></table>", PeopleSoftReader())
    assert page.text == "You have no advisor."


def test_a_page_never_comes_back_empty():
    assert "All that was here" in read("<div hidden>All that was here</div>").text


def test_erp_reports_are_offered_not_fetched():
    page = read("<script>function onLoad(){window.open('https://x/psc/view/%7bV2%7dabc/REPORT.pdf','','');}</script><p>Requirements</p>", PeopleSoftReader())
    assert page.text.split("\n") == ["! Ready: [Open REPORT.pdf]", "Requirements"]
    assert page.actions[0].how == {"do": "open", "url": "https://x/psc/view/%7bV2%7dabc/REPORT.pdf"}


def test_only_the_site_itself_can_be_reached():
    http = Http(["swd.bits-pilani.ac.in"])
    for url in ("https://example.com/", "http://127.0.0.1/", "https://swd.bits-pilani.ac.in.evil.com/", "file:///etc/passwd"):
        with pytest.raises(NetError, match="Refused"):
            http.request("GET", url)


def test_a_dead_route_is_skipped_and_the_good_one_remembered(monkeypatch):
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    threading.Thread(target=lambda: [server.accept() for _ in range(2)], daemon=True).start()
    # 127.0.0.2 has nobody listening on this port, like the address Docker swallows
    monkeypatch.setattr(net, "routes", lambda host, p: iter([("127.0.0.2", None), ("127.0.0.1", None)]))
    monkeypatch.setattr(net, "_winner", {})
    net.dial("site.test", port, 5).close()
    assert net._winner == {"site.test": ("127.0.0.1", None)}


def test_no_route_at_all_is_explained(monkeypatch):
    monkeypatch.setattr(net, "routes", lambda host, p: iter([("127.0.0.2", None)]))
    with pytest.raises(NetError, match="did not answer"):
        net.dial("site.test", 9, 3)


def test_firefox_session_files_can_be_read():
    # 'abcd' * 5 + 'end': four letters as they are, sixteen copied from four back, then the rest
    packed = b"mozLz40\0" + (23).to_bytes(4, "little") + bytes([0x4C]) + b"abcd" + bytes([4, 0]) + bytes([0x30]) + b"end"
    assert unpack_mozlz4(packed) == b"abcd" * 5 + b"end"


def test_only_cookies_of_the_site_are_taken():
    assert _matches(".erp.bits-pilani.ac.in", ["erp.bits-pilani.ac.in"]) and _matches("sis.erp.bits-pilani.ac.in", ["erp.bits-pilani.ac.in"])
    assert not _matches("accounts.google.com", ["erp.bits-pilani.ac.in"]) and not _matches("evilerp.bits-pilani.ac.in", ["erp.bits-pilani.ac.in"])
