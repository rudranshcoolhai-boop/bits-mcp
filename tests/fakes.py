"""Stand-ins for the two sites, so everything can be tested offline.

They answer the way the real servers do (checked against the live sites) and are
just as strict: a wrong state number, a missing hidden field or the text of a
button nobody pressed is an error. All names and data are made up.

FakeErp plays the standard PeopleSoft enrolment steps: pick a term, add a class
by number, review, finish. That part of the real ERP is only open for a few days
a year.
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import httpx2

ERP = "https://sis.erp.bits-pilani.ac.in"
SWD = "https://swd.bits-pilani.ac.in"


def page(body: str, title: str = "", head: str = "") -> httpx2.Response:
    return httpx2.Response(200, html=f"<!DOCTYPE html><html><head><title>{title}</title>{head}</head><body>{body}</body></html>")


class FakeErp:
    CLASSES = {"1234": ("CS F111-L1", "Open", ""), "5678": ("MATH F112-L2", "Closed", "Class is full."), "4321": ("PHY F110-P3", "Open", "")}

    def __init__(self):
        self.signed_in = True
        self.state = 1
        self.component = ""
        self.view = ""
        self.term = ""
        self.cart: list[str] = []
        self.enrolled: list[str] = []
        self.new_page = False  # "the university adds a page to the Registration tile"
        self.posts: list[str] = []
        self.referers: list[str] = []

    # -- pieces of PeopleSoft HTML, in the shape the real pages have

    def form(self, body: str, title: str, dialog: bool = False, message: str = "") -> httpx2.Response:
        self.state += 1
        hidden = "".join(f"<input type='hidden' name='{k}' id='{k}' value='{v}' />" for k, v in
                         {"ICType": "Panel", "ICElementNum": "0", "ICStateNum": self.state, "ICAction": "None", "ICSID": "abc123=", "ICChanged": "-1", "ICResubmit": "0"}.items())
        script = f"<script>var bDoModal_win21 = {str(dialog).lower()};\nvar bPromptPage_win21 = false;\nfunction onLoad() {{ {message} }}</script>"
        return page(f"""<form id='X' name='win21' method='post' action="{ERP}/psc/sisprd_21/EMPLOYEE/SA/c/{self.component}.GBL" autocomplete=off>
<div class='ps_box-toolshiddens' id='win21divPSTOOLSHIDDENS'><div class='x' id='win21divPSHIDDENFIELDS' style='display:none'>{hidden}</div></div>
<table><tr><td><a id='NEWWIN' href='#'>New Window</a> | <a id='HELP' href='#'>Help</a></td></tr></table>
<div class='ps_pspagecontainer' id='win21divPSPAGECONTAINER'><table class='PSPAGECONTAINER'><tr><td height='5'></td></tr><tr><td>{body}</td></tr></table></div></form>""", title, script)

    @staticmethod
    def button(name: str, label: str) -> str:
        return (f"<div id='win21div{name}'><a class='PSPUSHBUTTON Left' role='presentation' onclick='this.firstChild.firstChild.click()'><span><input type='button' name='{name}' "
                f"id='{name}' value='{label}' class='PSPUSHBUTTON' onclick=\"submitAction_win21(document.win21,this.id,event);\" /></span></a></div>")

    @staticmethod
    def message(text: str, buttons: str = "") -> str:
        return f'''addMsg("<div id=msgTitle style='display:none'>Message</div><div id=alertmsg><span class='popupText'><br />{text}</span></div>{buttons or "<input type='button' id='#ICOK' value='OK' onclick=closeMsg(this);>"}");playMsg();'''

    # -- the pages

    def cart_page(self, message: str = "") -> httpx2.Response:
        rows = "".join(f"""<tr id='trSSR_REGFORM_VW$0_row{n + 1}'><td class='PSLEVEL1GRIDODDROW'><DIV id='win21divP_DELETE${n}'><a name='P_DELETE${n}' id='P_DELETE${n}' href="javascript:submitAction_win21(document.win21,'P_DELETE${n}');"><img src='d.gif' alt='Delete' title='Delete' /></a></DIV></td>
<td>{self.CLASSES[c][0]}<br />({c})</td><td>MoWe 9:00AM - 9:50AM</td><td><img src='s.gif' alt='{self.CLASSES[c][1]}' title='{self.CLASSES[c][1]}' /></td></tr>""" for n, c in enumerate(self.cart))
        grid = f"<table class='PSLEVEL1GRID' id='SSR_REGFORM_VW$scroll$0'><tr><th>Delete</th><th>Class</th><th>Days/Times</th><th>Status</th></tr>{rows}</table>" if rows else "Your enrollment shopping cart is empty."
        go = self.button("DERIVED_REGFRM1_LINK_ADD_ENRL$82$", "Proceed to Step 2 of 3") if self.cart else ""
        return self.form(f"""<span class='PATRANSACTIONTITLE'>Add Classes</span>
<table><tr><td align='right'><DIV id='win21divDERIVED_REGFRM1_CLASS_NBRlbl'><label for='DERIVED_REGFRM1_CLASS_NBR' class='PSEDITBOXLABEL'><u>E</u>nter Class Nbr</label></DIV></td></tr>
<tr><td><DIV id='win21divDERIVED_REGFRM1_CLASS_NBR'><input type='text' name='DERIVED_REGFRM1_CLASS_NBR' id='DERIVED_REGFRM1_CLASS_NBR' value='' /></DIV></td><td>{self.button("DERIVED_REGFRM1_SSR_PB_ADDTOLIST2$9$", "enter")}</td></tr></table>
{grid}{go}""", "Add Classes", message=message)

    def get(self, url) -> httpx2.Response:
        q = parse_qs(url.query)
        name = url.path.rsplit("/", 1)[-1].removesuffix(".GBL")
        if name == "NUI_FRAMEWORK.PT_LANDINGPAGE":
            tile = f"{ERP}/psc/sisprd_newwin/EMPLOYEE/SA/c/NUI_FRAMEWORK.PT_AGSTARTPAGE_NUI.GBL?CONTEXTIDPARAMS=TEMPLATE_ID%3aPTPPNAVCOL&scname=ADMN_REGISTRATION"
            return page(f"<div id='win0divPTNUI_LAND_REC_GROUPLET$0'>Registration</div><script>var groupletList = [['win0groupletPTNUI_LAND_REC_GROUPLET$0','5','','{tile}','0','bGrouplet@1;']];</script>", "Homepage")
        if name == "PTGP_MENU.PTGP_GROUPLETS_FL":
            steps = [("Enrollment: Add Classes", "SA_LEARNER_SERVICES.SSR_SSENRL_CART"), ("Enrollment: Drop Classes", "SA_LEARNER_SERVICES.SSR_SSENRL_DROP")]
            steps += [("Elective Bidding", "BITS_CUSTOM_SS_MENU.BITS_NEW_BID_CMP")] if self.new_page else []
            return page("".join(f'<div stepLabel="{t}" class="ps_ag-step-button" href="{ERP}/psc/sisprd_19/EMPLOYEE/SA/c/{c}.GBL?NavColl=true">Step Label{t}</div>' for t, c in steps))
        if name == "NUI_FRAMEWORK.PTNUI_MENU_COMP":
            if "FLDR" not in q:
                return page(f"""<a href="javascript:PTNavBar.OpenInContentArea(%27{ERP}/psc/sisprd_19/EMPLOYEE/SA/c/NUI_FRAMEWORK.PTNUI_MENU_COMP.GBL?FLDR=SELF%27,%20%27SELF%27);">Self Service</a>""")
            return page(f"""<a href="javascript:PTNavBar.OpenInWindow(%27{ERP}/psp/sisprd_19/EMPLOYEE/SA/c/SA_LEARNER_SERVICES.SSR_SSENRL_EXAM.GBL%27,%27X%27);">View My Exam Schedule</a>""")
        self.component, self.view = name, "term"
        if name == "SA_LEARNER_SERVICES.SSR_SSENRL_CART":
            self.cart, self.term = [], ""
            return self.form("""<table class='PSLEVEL2GRID' id='SSR_DUMMY_RECV1$scroll$0'><tr><th>&nbsp;</th><th>Term</th><th>Career</th></tr>
<tr id='trSSR_DUMMY_RECV1$0_row1'><td><input type='radio' name='SSR_DUMMY_RECV1$sels$0' id='SSR_DUMMY_RECV1$sels$0$$0' value='0' /></td><td>FIRST SEMESTER 2030-2031</td><td>First Degree</td></tr>
<tr id='trSSR_DUMMY_RECV1$0_row2'><td><input type='radio' name='SSR_DUMMY_RECV1$sels$0' id='SSR_DUMMY_RECV1$sels$1$$0' value='1' /></td><td>SECOND SEMESTER 2030-2031</td><td>First Degree</td></tr></table>"""
                             + self.button("DERIVED_SSS_SCT_SSR_PB_GO", "Continue"), "Select Term")
        if name == "SA_LEARNER_SERVICES.SSR_SSENRL_DROP":
            self.view = "drop"
            rows = "".join(f"<tr><td><input type='hidden' name='DERIVED_REGFRM1_SSR_SELECT$chk${n}' id='DERIVED_REGFRM1_SSR_SELECT$chk${n}' value='N' /><input type='checkbox' name='DERIVED_REGFRM1_SSR_SELECT${n}' id='DERIVED_REGFRM1_SSR_SELECT${n}' value='Y' /></td><td>{self.CLASSES[c][0]} ({c})</td></tr>"
                           for n, c in enumerate(self.enrolled))
            return self.form(f"<table class='PSLEVEL1GRID'><tr><th>Select</th><th>Class</th></tr>{rows}</table>" + self.button("DERIVED_REGFRM1_LINK_DROP_ENRL$82$", "Drop Selected Classes"), "Drop Classes")
        if name == "BITS_CUSTOM_SS_MENU.BITS_NEW_BID_CMP":
            return self.form("""<table><tr><td><div id='win21divBID_PTSlbl'><label for='BID_PTS'>Points</label></div></td></tr><tr><td><div id='win21divBID_PTS'><input type='text' name='BID_PTS' id='BID_PTS' value='10' /></div></td></tr></table>"""
                             + self.button("BID_SUBMIT", "Submit Bid"), "Elective Bidding")
        return self.form("<span class='PSTEXT'>You have no access to the exam schedule at this time.</span>", "Student Exam Schedule")

    def post(self, form: dict[str, str]) -> httpx2.Response:
        action = form["ICAction"]
        self.posts.append(action)
        assert form["ICAJAX"] == "0" and form["ICSID"] == "abc123=", "hidden fields must come back unchanged"
        if form["ICStateNum"] != str(self.state):
            return self.form("This page is no longer available.", "Error")
        if any(k in form for k in ("DERIVED_SSS_SCT_SSR_PB_GO", "DERIVED_REGFRM1_LINK_ADD_ENRL$82$", "BID_SUBMIT")):
            return self.cart_page(self.message("The value for the field was over by 17 characters. (126,141)"))
        if action == "DERIVED_SSS_SCT_SSR_PB_GO":
            self.term, self.view = form.get("SSR_DUMMY_RECV1$sels$0", ""), "cart"
            return self.cart_page() if self.term else self.form("Select a term then select Continue." + self.button("DERIVED_SSS_SCT_SSR_PB_GO", "Continue"), "Select Term")
        if action == "DERIVED_REGFRM1_SSR_PB_ADDTOLIST2$9$":
            number = form.get("DERIVED_REGFRM1_CLASS_NBR", "")
            if number not in self.CLASSES:
                return self.cart_page(self.message(f"You have entered an invalid class number &#039;{number}&#039;. (14640,8)"))
            self.cart.append(number)
            return self.cart_page()
        if action.startswith("P_DELETE$"):
            return self.cart_page(self.message("Are you sure you want to delete this class?", "<input type='button' id='#ICYes' value='Yes' onclick=\\\"closeMsg(this);aAction_win21(document.win21, '#ICYes');\\\"><input type='button' id='#ICNo' value='No' onclick=\\\"closeMsg(this);aAction_win21(document.win21, '#ICNo');\\\">"))
        if action == "#ICYes":
            self.cart.pop(0)
            return self.cart_page()
        if action == "DERIVED_REGFRM1_LINK_ADD_ENRL$82$":
            return self.form("<span class='PATRANSACTIONTITLE'>Confirm classes</span>" + self.button("DERIVED_REGFRM1_SSR_PB_SUBMIT", "Finish Enrolling"), "Confirm classes")
        if action == "DERIVED_REGFRM1_SSR_PB_SUBMIT":
            rows = ""
            for c in self.cart:
                name, status, why = self.CLASSES[c]
                ok = status == "Open"
                self.enrolled += [c] if ok else []
                rows += f"<tr><td>{name}</td><td>{'Success: This class has been added to your schedule.' if ok else 'Error: ' + why}</td><td><img src='x.gif' alt='{'Success' if ok else 'Error'}' /></td></tr>"
            return self.form(f"<table class='PSLEVEL1GRID'><tr><th>Class</th><th>Message</th><th>Status</th></tr>{rows}</table>", "View results")
        if action == "DERIVED_REGFRM1_LINK_DROP_ENRL$82$":
            picked = [c for n, c in enumerate(self.enrolled) if form.get(f"DERIVED_REGFRM1_SSR_SELECT${n}") == "Y" and form.get(f"DERIVED_REGFRM1_SSR_SELECT$chk${n}") == "Y"]
            self.enrolled = [c for c in self.enrolled if c not in picked]
            return self.form(f"Dropped {', '.join(picked) or 'nothing'}.", "View results")
        return self.form(f"Unknown action {action}", "Error")

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if not self.signed_in:
            return httpx2.Response(302, headers={"location": "https://accounts.google.com/o/saml2/idp?SAMLRequest=x"})
        url = urlsplit(str(request.url))
        if request.method == "POST":
            return self.post({k: v[-1] for k, v in parse_qs(request.content.decode(), keep_blank_values=True).items()})
        self.referers.append(request.headers.get("referer", ""))
        return self.get(url)


class FakeSwd:
    MENU = "<div id='navcontainer'><ul id='navlist'><li><a href='StudentHome.aspx'>Main</a></li><li><a href='Certificates.aspx'>Certificates</a></li><li><a href='Leave.aspx'>Leave</a></li><li><a href='LogOff.aspx'>LogOff</a></li></ul></div>"

    def __init__(self):
        self.signed_in = True
        self.applied: list[str] = []
        self.logged_off = False
        self.uploads: list[bytes] = []

    def form(self, body: str, title: str, action: str, after: str = "") -> httpx2.Response:
        return page(f"""<div id='header'><font>BITS - PILANI</font></div>{self.MENU}<form method="post" action="./{action}" id="form1" enctype="multipart/form-data">
<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="STATE" /><input type="hidden" name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="VALID" />{body}</form>{after}""", title)

    def certificates(self, after: str = "") -> httpx2.Response:
        return self.form(f"""<div id='content'><h2>APPLY FOR CERTIFICATE</h2>SELECT CERTIFICATE TYPE:</br><select name="certDDL" id="certDDL"><option selected="selected" value="1">Bonafide</option><option value="2">Vacation</option></select>
<input type="submit" name="applyBtn" value="APPLY" id="applyBtn" /><h2>PREVIOUSLY APPLIED CERTIFICATES</h2>{'<br/>'.join(self.applied) or 'None'}</div>""", "Student Welfare Division", "Certificates.aspx", after)

    def leave(self, kind: str = "") -> httpx2.Response:
        days = "<br/>Days: <input name='daysBox' type='text' id='daysBox' value='' /><input type='file' name='proof' id='proof' /><input type='submit' name='sendBtn' value='Send' id='sendBtn' onclick=\"return confirm('Send this leave request?');\" />" if kind else ""
        options = "".join(f"<option {'selected=selected' if v == kind else ''} value='{v}'>{t}</option>" for v, t in (("", "Choose"), ("m", "Medical"), ("p", "Personal")))
        return self.form(f"""<div id='content'>Kind: <select name="kindDDL" id="kindDDL" onchange="javascript:setTimeout('__doPostBack(\\'kindDDL\\',\\'\\')', 0)">{options}</select>{days}
<a id="historyLink" href="javascript:__doPostBack('historyLink','')">History</a></div>""", "Leave", "Leave.aspx")

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = urlsplit(str(request.url)).path.rsplit("/", 1)[-1]
        if path == "LogOff.aspx":
            self.logged_off = True
            return page("bye")
        if not self.signed_in:
            return page("<form><input type='password' name='p'></form>", "Login") if path == "Login.aspx" else httpx2.Response(302, headers={"location": f"{SWD}/Login.aspx"})
        if request.method == "GET":
            return {"Certificates.aspx": self.certificates, "Leave.aspx": self.leave}.get(path, lambda: self.form("<h1>WELCOME</h1>", "Home", "StudentHome.aspx"))()
        raw = request.content
        if "multipart" in request.headers["content-type"]:
            mark = request.headers["content-type"].split("boundary=")[1].encode()
            parts = [p.split(b"\r\n\r\n", 1) for p in raw.split(b"--" + mark) if b"\r\n\r\n" in p]
            form = {h.split(b'name="')[1].split(b'"')[0].decode(): b.rstrip(b"\r\n") for h, b in parts}
            if form.get("proof"):
                self.uploads.append(form["proof"])
            form = {k: v.decode("utf-8", "replace") for k, v in form.items()}
        else:
            form = {k: v[-1] for k, v in parse_qs(raw.decode(), keep_blank_values=True).items()}
        assert form["__VIEWSTATE"] == "STATE" and form["__EVENTVALIDATION"] == "VALID"
        if "applyBtn" in form:
            self.applied.append({"1": "Bonafide", "2": "Vacation"}[form["certDDL"]])
            return self.certificates("<script>alert('Certificate request submitted.');</script>")
        if form.get("__EVENTTARGET") == "kindDDL":
            return self.leave(form["kindDDL"])
        if form.get("__EVENTTARGET") == "historyLink":
            return self.form("No leave taken.", "Leave history", "Leave.aspx")
        if "sendBtn" in form:
            self.applied.append(f"leave {form['kindDDL']} {form['daysBox']}")
            return self.form("Leave requested.", "Leave", "Leave.aspx")
        return self.form("?", "?", path)
