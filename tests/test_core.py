import json, threading, time, urllib.parse, urllib.request, queue

import pytest

from mailAssist.core import accounts, imap, mime, oauth, providers, service, smtp, storage
from mailAssist.core.errors import MailError

PASSWORD = 'รหัส secret"1'


def acct(dovecot=None, smtpPort=1, **k):
	a = accounts.newAccount("test@example.com", "other", {"imap": ("localhost", dovecot.port if dovecot else 1, "ssl"),
		"smtp": ("localhost", smtpPort, "starttls")}, name="สมชาย, ใจดี")
	a["password"] = PASSWORD
	a.update(k)
	return a


def raw(n, subject="ทดสอบ", body="สวัสดี", sender="ครู <kru@school.ac.th>", files=(), **k):
	a = {"email": sender.split("<")[1][:-1], "name": sender.split("<")[0].strip()}
	return mime.build(a, [("", "test@example.com")], [], [], "%s %d" % (subject, n), body, files, **k).as_bytes()


class UI:
	"""Stand-in for the wx event loop."""
	def __init__(self):
		self.q = queue.Queue()

	def deliver(self, fn, *a):
		self.q.put((fn, a))

	def wait(self, start, timeout=15):
		box = []
		start(lambda *a: box.append(a))
		end = time.time() + timeout
		while not box:
			fn, a = self.q.get(timeout=max(0.01, end - time.time()))
			fn(*a)
		return box[0]

	def until(self, cond, timeout=15):
		end = time.time() + timeout
		while not cond():
			assert time.time() < end, "timeout"
			try:
				fn, a = self.q.get(timeout=0.1)
				fn(*a)
			except queue.Empty:
				pass


@pytest.fixture
def ui():
	return UI()


@pytest.fixture
def seeded(dovecot):
	c = imap.Connection(acct(dovecot), ("password", PASSWORD))
	for i in range(12):
		c.append("INBOX", None, raw(i, files=[("รายงาน ประจำปี.pdf", "application/pdf", b"%PDF" + bytes(500))] if i == 3 else ()))
	c.m.create(imap.quote(imap.encodeName("งาน & เอกสาร")))
	c.close()
	return dovecot


def makeService(tmp_path, ui, a, days=30, sent=None):
	store = accounts.AccountStore(str(tmp_path))
	if not store.get(a["id"]):
		store.put(a)
	logs = []
	s = service.Service(str(tmp_path), store, days, ui.deliver, lambda i, e: (sent if sent is not None else []).append((i, e)),
		log=lambda t, e=None: logs.append((t, e)))
	s.logs = logs
	return s, s.workers[a["id"]]


def test_full_cycle(seeded, tmp_path, ui):
	s, w = makeService(tmp_path, ui, acct(seeded))
	r, e = ui.wait(lambda d: w.sync("INBOX", d))
	assert not e and r["total"] == 12 and r["new"] == []
	folders = {f["name"]: f["role"] for f in w.cache.folders()}
	assert folders["INBOX"] == "inbox" and folders["Trash"] == "trash" and "งาน & เอกสาร" in folders
	items = w.cache.state("INBOX").sorted()
	assert {i["subject"] for i in items} == {"ทดสอบ %d" % n for n in range(12)}
	third = next(i for i in items if i["subject"].endswith(" 3"))
	assert third["att"] and third["from"] == ["ครู", "kru@school.ac.th"] and abs(third["date"] - time.time()) < 60
	m, e = ui.wait(lambda d: w.message("INBOX", third["uid"], d))
	assert m.text == "สวัสดี" and m.attachments[0].name == "รายงาน ประจำปี.pdf" and m.attachments[0].size == 504
	assert "\\Seen" not in w.cache.state("INBOX").entries[third["uid"]]["flags"]
	_r, e = ui.wait(lambda d: w.setFlag("INBOX", [third["uid"]], "\\Seen", True, d))
	assert not e
	# everything is prefetched, then the server goes away
	v = w.cache.state("INBOX").validity
	ui.until(lambda: all(w.cache.hasBody("INBOX", v, i["uid"]) for i in items))
	target = next(f["raw"] for f in w.cache.folders() if f["name"] == "งาน & เอกสาร")
	_r, e = ui.wait(lambda d: w.move("INBOX", [items[0]["uid"]], target, d))
	assert not e and len(w.cache.state("INBOX").sorted()) == 11
	_r, e = ui.wait(lambda d: w.move("INBOX", [items[1]["uid"]], None, d, "trash"))
	assert not e
	r, e = ui.wait(lambda d: w.sync(target, d))
	assert r["total"] == 1
	moved, e = ui.wait(lambda d: w.move("INBOX", [items[2]["uid"], items[3]["uid"]], None, d, "archive"))
	assert len(moved["uids"]) == 2
	_r, e = ui.wait(lambda d: w.moveBack(moved, d))
	assert not e and len(w.cache.state("INBOX").sorted()) == 10
	moved, e = ui.wait(lambda d: w.move("INBOX", [w.cache.state("INBOX").sorted()[0]["uid"]], None, d, "archive"))
	_r, e = ui.wait(lambda d: w.moveBack(dict(moved, uids=None), d))  # server without UIDPLUS
	assert not e and len(w.cache.state("INBOX").sorted()) == 10
	r, e = ui.wait(lambda d: w.search("INBOX", {"subject": "ทดสอบ", "text": "สวัสดี"}, d))
	assert not e and not r["local"] and r["count"] == 10
	r, e = ui.wait(lambda d: w.search("INBOX", {"subject": "ทดสอบ 3", "unread": True}, d))
	assert r["count"] == 0
	assert s.logs == []
	s.terminate()

	seeded.proc.terminate(); seeded.proc.wait()
	s2, w2 = makeService(tmp_path, ui, s.store.all()[0])
	assert len(s2.inbox()) == 10
	m, e = ui.wait(lambda d: w2.message("INBOX", third["uid"], d))
	assert not e and m.text == "สวัสดี"
	r, e = ui.wait(lambda d: w2.search("INBOX", {"text": "สวัสดี"}, d))
	assert r["local"] and r["count"] == 10
	_r, e = ui.wait(lambda d: w2.sync("INBOX", d))
	assert e.code == "network" and len(s2.inbox()) == 10
	s2.terminate()
	for f in tmp_path.rglob("*"):
		if f.is_file():
			assert f.read_bytes()[:4] == b"TEST"


def test_no_offline_writes_nothing(seeded, tmp_path, ui):
	s, w = makeService(tmp_path, ui, acct(seeded), days=0)
	ui.wait(lambda d: w.sync("INBOX", d))
	uid = w.cache.state("INBOX").sorted()[0]["uid"]
	m, e = ui.wait(lambda d: w.message("INBOX", uid, d))
	assert m.text == "สวัสดี"
	time.sleep(0.3)
	assert [f.name for f in tmp_path.rglob("*") if f.is_file()] == ["accounts.dat"]
	s.terminate()


def test_deleted_elsewhere_and_reconnect(seeded, tmp_path, ui):
	s, w = makeService(tmp_path, ui, acct(seeded))
	ui.wait(lambda d: w.sync("INBOX", d))
	uid = w.cache.state("INBOX").sorted()[0]["uid"]
	c = imap.Connection(acct(seeded), ("password", PASSWORD))
	c.select("INBOX"); c.move([uid], "Trash"); c.append("INBOX", None, raw(99)); c.close()
	w._conn.m.sock.shutdown(2)  # the idle connection dies
	r, e = ui.wait(lambda d: w.sync("INBOX", d))
	assert not e and uid not in w.cache.state("INBOX").entries and len(r["new"]) == 1
	s.terminate()


def test_wrong_password_and_certificate(dovecot):
	with pytest.raises(MailError) as e:
		imap.Connection(acct(dovecot), ("password", "x"))
	assert e.value.code == "auth"
	good, imap.sslContext = imap.sslContext, imap._realContext
	try:
		with pytest.raises(MailError) as e:
			imap.Connection(acct(dovecot), ("password", PASSWORD))
		assert e.value.code == "certificate"
	finally:
		imap.sslContext = good


def compose(a, to, bcc=(), files=()):
	msg = mime.build(a, [("", t) for t in to], [], [("", b) for b in bcc], "เรื่อง", "เนื้อหา\n.จุด", files)
	return msg, list(to) + list(bcc)


def test_send(seeded, smtpd, tmp_path, ui):
	sent = []
	s, w = makeService(tmp_path, ui, acct(seeded, smtpd.port, ), sent=sent)
	a = s.store.all()[0]; 
	# aiosmtpd test server accepts only ASCII passwords; IMAP keeps the Thai one
	s.store.credentials = lambda acc, force=False, stored=True: ("password", PASSWORD if threading.current_thread().name.startswith("MailAssist-") else "secret")
	ui.wait(lambda d: w.sync("INBOX", d))
	st = w.cache.state("INBOX"); uid = st.sorted()[0]["uid"]
	msg, rcpt = compose(a, ["a@x.com", "bad@x.com"], ["hidden@x.com"], [("ไฟล์.txt", "text/plain", "ก".encode())])
	s.outbox.add(a["id"], msg, rcpt, 0, {"subject": "เรื่อง", "origin": {"account": a["id"], "raw": "INBOX", "validity": st.validity, "uid": uid, "flag": "\\Answered"}})
	ui.until(lambda: sent)
	item, err = sent[0]
	assert not err and list(item["refused"]) == ["bad@x.com"]
	frm, to, data, host = smtpd.got[0]
	assert to == ["a@x.com", "hidden@x.com"] and b"hidden" not in data and host == "[127.0.0.1]"
	m = mime.Message(data)
	assert m.text == "เนื้อหา\n.จุด" and m.sender == ("สมชาย, ใจดี", "test@example.com") and m.attachments[0].name == "ไฟล์.txt"
	assert "@example.com" in m.messageId
	ui.until(lambda: "\\Answered" in st.entries[uid]["flags"])
	r, e = ui.wait(lambda d: w.sync("Sent", d))
	assert r["total"] == 1 and s.outbox.list() == [] and not s.logs
	s.terminate()


def test_undo_offline_and_unsure(smtpd, tmp_path, ui, monkeypatch):
	sent = []
	a = acct(None, smtpd.port, password="secret")
	s, _w = makeService(tmp_path, ui, a, sent=sent)
	msg, rcpt = compose(a, ["a@x.com"])
	s.outbox.add(a["id"], msg, rcpt, 0.6, {"subject": "x", "compose": {"body": "กลับมาแก้"}})
	assert s.outbox.cancel()["compose"]["body"] == "กลับมาแก้"
	time.sleep(0.9)
	assert not smtpd.got and not sent
	# offline: kept and scheduled again
	good = s.store.get(a["id"])
	s.store.put(dict(good, smtp=["localhost", 1, "starttls"]))
	msg, rcpt = compose(a, ["a@x.com"])
	s.outbox.add(a["id"], msg, rcpt, 0, {"subject": "x"})
	ui.until(lambda: sent)
	assert sent[0][1].code == "network" and s.outbox.list()[0]["state"] == "waiting"
	s.store.put(good)
	s.outbox.retry(s.outbox.list()[0]["id"])
	ui.until(lambda: len(sent) == 2)
	assert sent[1][1] is None and len(smtpd.got) == 1
	# connection lost during hand-over: must not be repeated
	from mailAssist.lib import smtplib
	def lost(self, d):
		raise smtplib.SMTPServerDisconnected("lost")
	monkeypatch.setattr(smtplib.SMTP, "data", lost)
	msg, rcpt = compose(a, ["a@x.com"])
	s.outbox.add(a["id"], msg, rcpt, 0, {"subject": "x"})
	ui.until(lambda: len(sent) == 3)
	assert s.outbox.list()[0]["state"] == "unsure"
	s.terminate()
	s2, _ = makeService(tmp_path, ui, a)
	assert s2.outbox.list()[0]["state"] == "unsure"
	s2.terminate()


# ---------------------------------------------------------------- parsing

def test_headers():
	d = mime.decodeHeader
	assert d("=?windows-874?B?" + __import__("base64").b64encode("สวัสดี".encode("cp874")).decode() + "?=") == "สวัสดี"
	b = "ประชุม".encode(); import base64
	split = "=?utf-8?B?%s?=\r\n =?utf-8?B?%s?=" % (base64.b64encode(b[:4]).decode(), base64.b64encode(b[4:]).decode())
	assert d(split) == "ประชุม"
	m = mime.Message("From: ร้านค้า <a@b.co>\r\nSubject: หัวเรื่องดิบ\r\n\r\nx".encode())
	assert m.subject == "หัวเรื่องดิบ" and m.sender == ("ร้านค้า", "a@b.co")
	m = mime.Message("Subject: ดิบ\r\n\r\nx".encode("cp874"))
	assert m.subject == "ดิบ"
	assert "\u202e" not in d("a\u202egpj.exe")
	assert mime.parseAddresses('"Doe, J" <j@x.com>, k@x.com') == [("Doe, J", "j@x.com"), ("", "k@x.com")]


def test_split_addresses():
	good, bad = mime.splitAddresses('สมชาย <a@x.com>; b@y.co.th, "ก, ข" <c@z.com>, ผิด, a@x.com, d@@x.com')
	assert good == [("สมชาย", "a@x.com"), ("", "b@y.co.th"), ("ก, ข", "c@z.com")] and bad == ["ผิด", "d@@x.com"]
	assert mime.splitAddresses(mime.formatAddress('ก, "ข"', "c@z.com"))[0][0][1] == "c@z.com"


def test_html():
	t, links = mime.htmlToText("<head><title>no</title></head><p>หนึ่ง<p>สอง <a href='https://evil.com/x'>https://bank.com</a>"
		"<div style='display:none'>ซ่อน<br>มาก</div><img src=x alt=โลโก้><ul><li>ก<li>ข</ul><script>bad()</script><blockquote>เก่า<br>สองบรรทัด</blockquote>จบ")
	assert "ซ่อน" not in t and "bad" not in t and "no" not in t
	assert t.startswith("หนึ่ง\n\nสอง https://bank.com") and "- ก\n- ข" in t and "> เก่า\n> สองบรรทัด" in t and t.endswith("จบ")
	assert links == [("https://bank.com", "https://evil.com/x")]


def test_quotes():
	assert mime.splitQuoted("ใหม่\n\nOn Mon, Jan 1, 2026 at 1:00 PM A <a@b.c>\nwrote:\n> เก่า")[0] == "ใหม่"
	assert mime.splitQuoted("ใหม่\n\nเมื่อ จ. 1 ม.ค. 2026 เวลา 10:00 สมชาย <a@b.c> เขียนว่า:\n\n> เก่า")[0] == "ใหม่"
	assert mime.splitQuoted("ใหม่\nFrom: A\nSent: Monday\nTo: B\n\nเก่า")[0] == "ใหม่"
	assert mime.splitQuoted("> ถาม\nตอบ")[0] == "> ถาม\nตอบ"
	assert mime.splitQuoted("---------- Forwarded message ----------\nFrom: x")[1] == ""


def test_attachment_words_and_names():
	assert mime.mentionsAttachment("ส่งไฟล์แนบมาให้") and mime.mentionsAttachment("see attached")
	assert not mime.mentionsAttachment("ขอบคุณ\n\nOn Mon, Jan 1, 2026 A wrote:\n> see attached")
	assert mime.safeFileName("../../a:b.exe") == "_.._a_b.exe" and mime.safeFileName("con.txt") == "_con.txt" and mime.safeFileName("..") == "attachment"


def test_fetch_literal_in_structure():
	items = [(b'1 (UID 5 FLAGS (\\Seen) INTERNALDATE "05-Dec-2026 10:00:00 +0700" RFC822.SIZE 9 BODYSTRUCTURE ("x" ("attachment" ("filename" {3}', b"a)b"),
		(b')) BODY[HEADER.FIELDS (DATE FROM)] {20}', b"Subject: s\r\nFrom: a@b.c\r\n"), b")",
		(b'2 (BODY[HEADER.FIELDS (DATE)] {2}', b"\r\n"), b" UID 6 FLAGS ())"]
	a, b = [imap.parseEntry(g) for g in imap.groupFetch(items)]
	assert a["uid"] == 5 and a["att"] and a["subject"] == "s" and a["date"] == 1796439600 and a["flags"] == ["\\Seen"]
	assert b["uid"] == 6


def test_folder_names():
	for n in ("งาน & เอกสาร", "a&b", "日本/ก"):
		assert imap.decodeName(imap.encodeName(n)) == n
	f = imap.parseList([b'(\\HasNoChildren \\All) "/" "[Gmail]/&DggOFA5rDiEOMg4i-"', b'(\\Noselect) "/" "[Gmail]"',
		b'() "." INBOX.Sent', b'() "." "INBOX"', (b'() "/" {5}', b'a"b\\c'), b''])
	assert [x["role"] for x in f] == ["all", "", "sent", "inbox", ""] and not f[1]["select"] and f[4]["raw"] == 'a"b\\c'


# ---------------------------------------------------------------- providers and OAuth

def test_discover():
	def get(url):
		assert "secret.person" not in url
		if "dns.google" in url:
			return json.dumps({"Answer": [{"data": "1 aspmx.l.google.com."}]} if "school" in url else {}).encode()
		if "thunderbird" in url and "isp" in url:
			return b"<c><incomingServer type='imap'><hostname>imap.isp.net</hostname><port>993</port><socketType>SSL</socketType></incomingServer><outgoingServer type='smtp'><hostname>smtp.isp.net</hostname><port>25</port><socketType>plain</socketType></outgoingServer><outgoingServer type='smtp'><hostname>smtp.isp.net</hostname><port>587</port><socketType>STARTTLS</socketType></outgoingServer></c>"
		raise OSError
	assert providers.discover("secret.person@gmail.com", get) == ("gmail", None)
	assert providers.discover("secret.person@school.ac.th", get) == ("workspace", None)
	assert providers.discover("secret.person@isp.net", get)[1]["smtp"] == ("smtp.isp.net", 587, "starttls")
	assert providers.discover("secret.person@none.org", get)[1]["guess"]
	assert providers.discover("a@bad/..", get) == ("other", None)


CID = {"google": "1.apps.googleusercontent.com", "graph": "12345678-1234-1234-1234-123456789012", "microsoft": "12345678-1234-1234-1234-123456789012"}


@pytest.mark.parametrize("kind", ["google", "microsoft", "graph"])
def test_oauth(kind, tmp_path):
	posts = []

	def post(url, data):
		posts.append(data)
		return {"access_token": "A%d" % len(posts), "refresh_token": "R", "expires_in": 3600, "scope": oauth.SERVICES[kind]["scope"],
			"id_token": "x.%s.y" % oauth._b64url(json.dumps({"email": "me@x.com"}).encode())}

	def browser(url):
		q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
		def visit():
			for state in ("forged", q["state"]):
				try:
					urllib.request.urlopen(q["redirect_uri"].replace("localhost", "127.0.0.1") + "/?code=C&state=" + state).read()
				except urllib.error.HTTPError:
					assert state == "forged"
		threading.Thread(target=visit).start()
	email, token = oauth.signIn(kind, {"client_id": CID[kind]}, openBrowser=browser, post=post)
	assert email == "me@x.com" and token["access"] == "A1" and posts[0]["code"] == "C"
	store = accounts.AccountStore(str(tmp_path))
	a = accounts.newAccount("me@x.com", "microsoft", auth=kind)
	a["token"] = dict(token, expires=0)
	store.put(a)
	real, oauth.refresh.__defaults__ = oauth.refresh.__defaults__, (post,)
	try:
		assert store.credentials(a) == ("token", "A2") and store.credentials(store.get(a["id"])) == ("token", "A2")
	finally:
		oauth.refresh.__defaults__ = real
	assert accounts.AccountStore(str(tmp_path)).all()[0]["token"]["access"] == "A2"


def test_oauth_errors():
	assert oauth._oauthError("invalid_grant", "AADSTS65001: x").code == "admin_consent"
	assert oauth._oauthError("invalid_grant").code == "need_login"
	c = threading.Event(); c.set()
	with pytest.raises(MailError) as e:
		oauth.signIn("google", {"client_id": CID["google"]}, cancel=c, openBrowser=lambda u: None)
	assert e.value.code == "cancelled"


def test_refused_sign_in_is_not_repeated(dovecot, tmp_path, ui):
	s, w = makeService(tmp_path, ui, acct(dovecot, password="wrong"))
	_r, e = ui.wait(lambda d: w.sync("INBOX", d))
	assert e.code == "auth" and w.error.code == "auth"
	tried = []
	w.submit = lambda *a, **k: tried.append(a)
	w.background()
	assert not tried
	w.sync("INBOX")  # but the user may always try
	assert tried
	s.terminate()


def test_encryption(tmp_path):
	"""On Windows this uses the real DPAPI."""
	data = "สวัสดี".encode() * 500
	secret = storage.protect(data)
	assert data[:30] not in secret and storage.unprotect(secret) == data
	assert storage.unprotect(storage.protect(b"")) == b""
	path = str(tmp_path / "x" / "a.dat")
	storage.writeJson(path, {"ก": 1})
	assert storage.readJson(path, None) == {"ก": 1}
	with open(path, "wb") as f:
		f.write(b"damaged")
	assert storage.readJson(path, "default") == "default" and (tmp_path / "x" / "a.dat.bad").exists()


def test_accounts_file(tmp_path):
	store = accounts.AccountStore(str(tmp_path))
	store.put(acct())
	store.put(dict(store.all()[0], name="ใหม่"))
	again = accounts.AccountStore(str(tmp_path))
	assert len(again.all()) == 1 and again.all()[0]["name"] == "ใหม่" and again.all()[0]["password"] == PASSWORD
	assert b"secret" not in (tmp_path / "accounts.dat").read_bytes()


def test_sign_in_variants(dovecot, monkeypatch):
	(dovecot.base / "users").write_text("short:{PLAIN}pw1\nfull@example.com:{PLAIN}pw2\n")
	a = acct(dovecot, email="short@example.com", username="short@example.com", password="pw1")
	monkeypatch.setattr(smtp, "connect", lambda account, credentials: imap.Connection(account, credentials))
	service.testAccount(a, ("password", "pw1"))
	assert a["username"] == "short"
	a = acct(dovecot, email="full@example.com", username="full@example.com")
	with pytest.raises(MailError) as e:
		service.testAccount(a, ("password", "bad"))
	assert e.value.code == "auth" and e.value.part == "imap" and "AUTHENTICATIONFAILED" in e.value.detail and a["username"] == "full@example.com"
	# offers PLAIN, but only LOGIN works
	from mailAssist.lib import imaplib

	def refuse(self, mechanism, fn):
		raise self.error("PLAIN refused")
	monkeypatch.setattr(imaplib.IMAP4, "authenticate", refuse)
	with pytest.raises(MailError):
		imap.Connection(a, ("password", "pw2"))
	service.testAccount(a, ("password", "pw2"))
	assert a["login"] == "LOGIN" and a["username"] == "full@example.com"
	imap.Connection(a, ("password", "pw2")).close()  # remembered
	with pytest.raises(MailError) as e:
		service.testAccount(a, ("password", "bad"))
	assert e.value.detail == "PLAIN refused"
