import base64, json, time, types

import pytest

from mailAssist.core import graph, imap, invite, mime, safety, server
from mailAssist.core.errors import MailError
from test_graph import fake  # noqa: F401


def msg(text, **headers):
	h = "".join("%s: %s\r\n" % (k.replace("_", "-"), v) for k, v in headers.items())
	return mime.Message((h + "Content-Type: text/html; charset=utf-8\r\n\r\n" + text).encode())


def codes(m, contacts=()):
	return [r[0] for r in safety.check(m, contacts)]


def test_safety():
	ok = msg("<a href='https://shop.com/x'>ดูสินค้า</a>", From="Shop <news@shop.com>", Authentication_Results="mx.google.com; spf=pass; dmarc=pass")
	assert codes(ok) == []
	assert codes(msg("x", From='"ceo@corp.com" <a@evil.net>')) == ["name_address"]
	assert codes(msg("x", From="a@bank.com", Authentication_Results="mx; dmarc=fail (p=REJECT)")) == ["auth"]
	# a forged pass further down does not help, and a forged fail further down does not hurt
	two = mime.Message(b"Authentication-Results: mx; dmarc=pass\r\nAuthentication-Results: x; dmarc=fail\r\nFrom: a@b.com\r\n\r\nx")
	assert not two.authFailed
	known = [("สมชาย ใจดี", "somchai@school.ac.th")]
	assert codes(msg("x", From="สมชาย  ใจดี <boss@gmail.com>"), known) == ["impostor"]
	assert codes(msg("x", From="สมชาย ใจดี <somchai@school.ac.th>"), known) == []
	assert codes(msg("x", From="a@corp.com", Reply_To="a@gmail.com")) == ["reply"]
	assert codes(msg("<a href='https://evil.net'>bank.com</a><a href='http://1.2.3.4/x'>คลิก</a><a href='https://xn--pypal-4ve.com'>ok</a>", From="a@b.com")) == ["link", "ip", "idn"]
	assert codes(msg("<a href='https://xn--12c1fe0br.com/'>ไทย</a>", From="a@b.com")) == []


@pytest.mark.parametrize("subject,text,code", [
	("รหัส OTP", "รหัส OTP ของคุณคือ 482913 (Ref: 7734) ใช้ได้ 5 นาที", "482913"),
	("Your code", "G-583920 is your Google verification code.", "583920"),
	("Login", "Use 123-456 as your one-time code. © 2026 Company", "123456"),
	("Your verification code is 7781", "Hello", "7781"),
	("รหัสยืนยัน", "กรุณากรอกรหัส 2041 ภายในปี 2569", "2041"),
	("ใบแจ้งหนี้", "ยอด 1500 บาท โทร 0812345678", None),
	("Code", "Order code: https://x.co/123456", None),
	("OTP", "อ้างอิง 998877 รหัสผ่าน 114455", "114455"),
])
def test_code(subject, text, code):
	assert safety.findCode(mime.Message(("Subject: %s\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n%s" % (subject, text)).encode())) == code


def test_unsubscribe():
	def u(value, post=""):
		return safety.unsubscribe(mime.Message(("List-Unsubscribe: %s\r\nList-Unsubscribe-Post: %s\r\n\r\nx" % (value, post)).encode()))
	assert u("<mailto:u@x.com?subject=stop%20me>,\r\n <https://x.com/u?a=1>", "List-Unsubscribe=One-Click") == ("post", "https://x.com/u?a=1")
	assert u("<https://x.com/u>, <mailto:u@x.com?subject=stop%20me>") == ("mail", "u@x.com", "stop me")
	assert u("<https://x.com/u>") == ("web", "https://x.com/u") and u("<http://x.com/u>") is None and u("") is None
	assert u("<mailto:a@x.com,b@y.com>") is None


ICS = """BEGIN:VCALENDAR
METHOD:REQUEST
BEGIN:VTIMEZONE
TZID:Weird, Zone
BEGIN:STANDARD
DTSTART:20071104T020000
TZOFFSETTO:-0500
RRULE:FREQ=YEARLY;BYDAY=1SU;BYMONTH=11
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:20070311T020000
TZOFFSETTO:-0400
RRULE:FREQ=YEARLY;BYDAY=2SU;BYMONTH=3
END:DAYLIGHT
END:VTIMEZONE
BEGIN:VEVENT
UID:abc@x
SEQUENCE:2
DTSTART;TZID="Weird, Zone":%s
DTEND;TZID="Weird, Zone":%s
SUMMARY:ประชุม\\, ครู
LOCATION:ห้อง 1
ORGANIZER;CN="ผอ: ใหญ่":mailto:boss@x.com
ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:me@x.com
BEGIN:VALARM
SUMMARY:not this
END:VALARM
END:VEVENT
END:VCALENDAR
"""


def test_invite():
	import calendar
	i = invite.parse(ICS % ("20260715T100000", "20260715T113000"))
	assert i.start == calendar.timegm((2026, 7, 15, 14, 0, 0)) and i.end - i.start == 5400 and not i.zone
	assert invite.parse(ICS % ("20260115T100000", "20260115T110000")).start == calendar.timegm((2026, 1, 15, 15, 0, 0))
	assert i.summary == "ประชุม, ครู" and i.organizer == ("ผอ: ใหญ่", "boss@x.com") and i.canReply
	msg_ = invite.reply(i, {"email": "me@x.com", "name": "ฉัน"}, "ACCEPTED")
	got = mime.Message(msg_.as_bytes())
	assert got.subject == "Accepted: ประชุม, ครู" and got.to == [("ผอ: ใหญ่", "boss@x.com")]
	back = invite.parse(got.calendar)
	assert back.method == "REPLY" and back.uid == "abc@x" and back.start == i.start and not back.canReply
	assert 'ATTENDEE;PARTSTAT=ACCEPTED;CN="ฉัน":mailto:me@x.com' in got.calendar.replace("\r\n ", "") and "SEQUENCE:2" in got.calendar
	assert "method=\"REPLY\"" in msg_.as_string() or "method=REPLY" in msg_.as_string()
	assert all(len(x.encode()) <= 75 for x in got.calendar.splitlines())
	day = invite.parse("BEGIN:VCALENDAR\nMETHOD:CANCEL\nBEGIN:VEVENT\nUID:1\nDTSTART;VALUE=DATE:20260101\nEND:VEVENT\nEND:VCALENDAR")
	assert day.allDay and day.cancelled and not day.canReply
	odd = invite.parse("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nDTSTART;TZID=Mars:20260101T100000\nEND:VEVENT\nEND:VCALENDAR")
	assert odd.zone == "Mars" and invite.parse("junk") is None


def test_invite_in_message():
	raw = ("From: a@b.com\r\nMIME-Version: 1.0\r\nContent-Type: multipart/alternative; boundary=B\r\n\r\n--B\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nเชิญ\r\n--B\r\n"
		"Content-Type: text/calendar; charset=utf-8; method=REQUEST\r\n\r\n" + (ICS % ("20260715T100000", "20260715T113000")) + "\r\n--B--\r\n").encode()
	m = mime.Message(raw)
	assert m.text == "เชิญ" and [a.name for a in m.attachments] == ["invite.ics"] and invite.parse(m.calendar).uid == "abc@x"


def test_gmail_labels():
	c = imap.Connection.__new__(imap.Connection)
	c.gmail, sent = True, []
	answers = []
	c.m = types.SimpleNamespace(uid=lambda *a: (sent.append(a), ("OK", answers))[1])
	folders = [{"name": n, "role": r} for n, r in (("INBOX", "inbox"), ("งาน", ""), ("[Gmail]", ""), ("บ้าน/ลูก", ""))]
	th = imap.encodeName("งาน")
	answers[:] = [('1 (X-GM-LABELS ("\\\\Inbox" "\\\\Important" "%s" Plain "a (b)") UID 5)' % th).encode()]
	assert c.labels(5, folders) == (["Plain", "a (b)", "งาน", "บ้าน/ลูก"], ["งาน", "Plain", "a (b)"])
	answers[:] = [(b'1 (UID 5 X-GM-LABELS (foo {5}', b'a"b)c'), b' bar))']
	assert c.labels(5, [])[1] == ["foo", 'a"b)c', "bar"]
	answers[:] = [b"1 (X-GM-LABELS () UID 5)"]
	assert c.labels(5, [])[1] == []
	sent.clear()
	c.setLabels([5, 6], ["งาน"], ["x y"])
	assert sent == [("STORE", "5,6", "+X-GM-LABELS.SILENT", '("%s")' % th), ("STORE", "5,6", "-X-GM-LABELS.SILENT", '("x y")')]
	c.gmail = False
	with pytest.raises(MailError):
		c.labels(5, [])


@pytest.fixture
def api(monkeypatch):
	calls, answers = [], {}

	def request(self, method, path, body=None, *a, **k):
		calls.append((self._base, method, path, body))
		r = answers.get((method, path), {})
		if isinstance(r, Exception):
			raise r
		return json.dumps(r).encode()
	monkeypatch.setattr(graph.Client, "request", request)
	return calls, answers


def test_google_settings(api):
	calls, answers = api
	g = server.open_({"auth": "google"}, None)
	answers["GET", "/settings/vacation"] = {"enableAutoReply": True, "responseBodyHtml": "ลา<br>พัก", "startTime": "1000000", "endTime": "2000000"}
	assert g.getReply() == {"on": True, "subject": "", "text": "ลา\nพัก", "contacts": False, "start": 1000, "end": 2000}
	g.setReply({"on": True, "subject": "s", "text": "t", "contacts": True, "start": 5, "end": 0})
	assert calls[-1][1:] == ("PUT", "/settings/vacation", {"enableAutoReply": True, "responseSubject": "s", "responseBodyPlainText": "t", "restrictToContacts": True, "startTime": "5000"})
	assert calls[-1][0] == server.GMAIL
	answers["GET", "/labels"] = {"labels": [{"id": "L1", "name": "งาน"}]}
	g.addRule("a@b.com", {"raw": "x", "name": "งาน"}, True)
	assert calls[-1][3] == {"criteria": {"from": "a@b.com"}, "action": {"addLabelIds": ["L1"], "removeLabelIds": ["UNREAD", "INBOX"]}}
	answers["GET", "/settings/filters"] = {"filter": [dict(calls[-1][3], id="F")]}
	assert g.rules() == [{"id": "F", "when": {"from": "a@b.com"}, "folder": "งาน", "read": True, "archive": True}]
	for text, code in (("PERMISSION_DENIED Request had insufficient authentication scopes.", "more_consent"),
		("PERMISSION_DENIED Gmail API has not been used in project 1", "api_off"), ("other", "rejected")):
		answers["GET", "/settings/vacation"] = MailError("rejected", text)
		with pytest.raises(MailError) as e:
			g.getReply()
		assert e.value.code == code
	with pytest.raises(MailError):
		server.open_({"auth": "password"}, None)


def test_microsoft_settings(api):
	calls, answers = api
	m = server.open_({"auth": "graph"}, None)
	start, end = server.dayStart(2026, 12, 31), server.dayEnd(2026, 12, 31)
	assert end - start == 86400 - 60
	m.setReply({"on": True, "subject": "", "text": "a<b\nc", "contacts": True, "start": start, "end": end})
	v = calls[-1][3]["automaticRepliesSetting"]
	assert v["status"] == "scheduled" and v["externalReplyMessage"] == "a&lt;b<br>c" and v["externalAudience"] == "contactsOnly"
	answers["GET", "/me/mailboxSettings"] = {"automaticRepliesSetting": v}
	assert m.getReply() == {"on": True, "subject": None, "text": "a<b\nc", "contacts": True, "start": start, "end": end}
	m.setReply({"on": False, "subject": "", "text": "", "contacts": False, "start": 0, "end": 0})
	assert calls[-1][3]["automaticRepliesSetting"]["status"] == "disabled"
	m.addRule("a@b.com", {"raw": "F9", "name": "x"}, False)
	assert calls[-1][3]["actions"] == {"stopProcessingRules": True, "moveToFolder": "F9"}
	answers["GET", "/me/mailFolders/inbox/messageRules"] = {"value": [dict(calls[-1][3], id="R/1")]}
	assert m.rules()[0]["when"]["from"] == "a@b.com" and m.rules()[0]["folder"] == "F9"
	m.deleteRule("R/1")
	assert calls[-1][1:3] == ("DELETE", "/me/mailFolders/inbox/messageRules/R%2F1")


def test_graph_categories(api):
	calls, answers = api
	c = graph.Connection({}, None)
	answers["GET", "/me/outlook/masterCategories"] = {"value": [{"displayName": "แดง"}, {"displayName": "งาน"}]}
	answers["GET", "/me/messages/A%2F1?$select=categories"] = {"categories": ["แดง", "เก่า"]}
	assert c.labels("A/1", []) == (["งาน", "เก่า", "แดง"], ["แดง", "เก่า"])
	c.setLabels(["A/1"], ["งาน"], ["เก่า"])
	assert calls[-1][3] == {"categories": ["แดง", "งาน"]}
