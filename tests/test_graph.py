"""Microsoft Graph connection against a small imitation of the service."""
import base64, http.server, json, re, threading, time, urllib.parse

import pytest

from mailAssist.core import accounts, graph, mime
from mailAssist.core.errors import MailError
from test_core import UI, makeService


class Fake(http.server.BaseHTTPRequestHandler):
	def log_message(self, *a):
		pass

	def out(self, code, body=None, headers=()):
		data = body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else b""
		self.send_response(code)
		for k, v in headers:
			self.send_header(k, v)
		self.send_header("Content-Length", str(len(data)))
		self.end_headers()
		self.wfile.write(data)

	def handleAny(self):
		s = self.server
		n = int(self.headers.get("Content-Length") or 0)
		body = self.rfile.read(n)
		url = urllib.parse.urlparse(self.path)
		path, q = urllib.parse.unquote(url.path)[5:], {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
		s.log.append((self.command, path, q, self.headers.get("Prefer")))
		if path.startswith("/upload"):
			assert not self.headers.get("Authorization")
			s.uploads.append((self.headers["Content-Range"], len(body)))
			return self.out(201, {})
		if self.headers.get("Authorization") != "Bearer " + s.token:
			return self.out(401, {"error": {"code": "InvalidAuthenticationToken", "message": "x"}})
		if s.fail:
			code, headers = s.fail.pop(0)
			return self.out(code, {"error": {"code": "Busy", "message": "m"}}, headers)
		if path == "/$batch":
			known = {"inbox": "F1", "deleteditems": "F2", "sentitems": "F3"}
			return self.out(200, {"responses": [{"id": r["id"], "status": 200, "body": {"id": known[r["url"].split("/")[3].split("?")[0]]}}
				if r["url"].split("/")[3].split("?")[0] in known else {"id": r["id"], "status": 404, "body": {}} for r in json.loads(body)["requests"]]})
		if path == "/me/mailFolders":
			return self.out(200, {"value": [{"id": "F1", "displayName": "กล่องขาเข้า", "childFolderCount": 1},
				{"id": "F2", "displayName": "ถังขยะ"}, {"id": "F3", "displayName": "ส่งแล้ว"}]})
		if path == "/me/mailFolders/F1/childFolders":
			return self.out(200, {"value": [{"id": "F/4=", "displayName": "งาน"}]})
		if path == "/me/translateExchangeIds":
			return self.out(200, {"value": [{"sourceId": i, "targetId": i[4:]} for i in json.loads(body)["inputIds"]]})
		if path == "/me/sendMail" or path == "/me/messages" and self.command == "POST":
			assert self.headers["Content-Type"] == "text/plain"
			s.sent.append((path, base64.b64decode(body, validate=True)))
			return self.out(202) if path.endswith("sendMail") else self.out(201, {"id": "D1"})
		m = re.fullmatch(r"/me/messages/D1(/.*)?", path)
		if m:
			info = json.loads(body) if body else None
			s.sent.append((self.command + (m.group(1) or ""), info))
			return self.out(201, {"uploadUrl": graph.BASE + "/upload/1"} if (m.group(1) or "").endswith("Session") else {})
		m = re.fullmatch(r"/me/mailFolders/(.+?)(/messages)?", path)
		if m or path == "/me/messages":
			folder = m and {"inbox": "F1"}.get(m.group(1), m.group(1))
			rows = [x for x in s.mail.values() if not folder or x["_f"] == folder]
			if m and not m.group(2):
				return self.out(200, {"id": folder, "totalItemCount": len(rows)})
			if "$filter" in q:
				since = re.search(r"ge (\S+)", q["$filter"]).group(1)
				rows = [x for x in rows if x["receivedDateTime"] >= since and not ("isRead eq false" in q["$filter"] and x["isRead"])]
			if "$search" in q:
				assert "$orderby" not in q and "$filter" not in q and "Immutable" not in self.headers["Prefer"]
				word = re.search(r"subject:(\S+?)(\"| |$)", q["$search"]).group(1)
				rows = [dict(x, id="rest" + x["id"]) for x in rows if word in x["subject"]]
			else:
				rows.sort(key=lambda x: x["receivedDateTime"], reverse=True)
			skip = int(q.get("skip", 0)); top = min(3, int(q["$top"]))
			answer = {"value": [{k: v for k, v in x.items() if k[0] != "_"} for x in rows[skip:skip + top]], "@odata.count": len(rows)}
			if len(rows) > skip + top:
				answer["@odata.nextLink"] = graph.BASE + url.path[5:] + "?" + urllib.parse.urlencode(dict(q, skip=skip + top))
			return self.out(200, answer)
		m = re.fullmatch(r"/me/messages/(.+?)(/\$value|/move)?", path)
		x = s.mail.get(m.group(1))
		if not x:
			return self.out(404, {"error": {"code": "ErrorItemNotFound", "message": "gone"}})
		if m.group(2) == "/$value":
			return self.out(200, x["_raw"])
		if m.group(2) == "/move":
			x["_f"] = {"inbox": "F1"}.get(json.loads(body)["destinationId"], json.loads(body)["destinationId"])
		elif self.command == "PATCH":
			x.update(json.loads(body))
		return self.out(200, {k: v for k, v in x.items() if k[0] != "_"})
	do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = handleAny


@pytest.fixture
def fake(monkeypatch):
	s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
	s.log, s.sent, s.uploads, s.fail, s.token, s.mail = [], [], [], [], "T1", {}
	for i in range(8):
		raw = mime.build({"email": "kru@x.com", "name": "ครู"}, [("", "me@hotmail.com")], [], [], "เรื่อง%d" % i, "เนื้อหา %d" % i).as_bytes()
		if i == 5:
			raw += b"x" * 3000000
		s.mail["AA/%d=" % i] = {"id": "AA/%d=" % i, "subject": "เรื่อง%d" % i, "from": {"emailAddress": {"name": "ครู", "address": "kru@x.com"}},
			"toRecipients": [], "receivedDateTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600 * (9 - i))),
			"isRead": i < 4, "flag": {"flagStatus": "notFlagged"}, "hasAttachments": False, "internetMessageId": "<%d@x>" % i, "_f": "F1", "_raw": raw}
	threading.Thread(target=s.serve_forever, daemon=True).start()
	monkeypatch.setattr(graph, "BASE", "http://127.0.0.1:%d/v1.0" % s.server_address[1])
	yield s
	s.shutdown()


def account():
	a = accounts.newAccount("me@hotmail.com", "microsoft")
	a["token"] = {"access": "T1", "refresh": "R", "expires": time.time() + 3000, "client": {"client_id": "c"}}
	return a


def test_cycle(fake, tmp_path):
	ui, sent = UI(), []
	a = account()
	assert a["auth"] == "graph"
	s, w = makeService(tmp_path, ui, a, sent=sent)
	r, e = ui.wait(lambda d: w.sync("INBOX", d))
	assert not e and r["total"] == 8
	names = {f["name"]: (f["role"], f["raw"]) for f in w.cache.folders()}
	assert names == {"กล่องขาเข้า": ("inbox", "INBOX"), "ถังขยะ": ("trash", "F2"), "ส่งแล้ว": ("sent", "F3"), "กล่องขาเข้า/งาน": ("", "F/4=")}
	items = w.cache.state("INBOX").sorted()
	assert [i["subject"] for i in items] == ["เรื่อง%d" % i for i in range(7, -1, -1)] and items[0]["flags"] == [] and "\\Seen" in items[7]["flags"]
	uid = items[0]["uid"]
	m, e = ui.wait(lambda d: w.message("INBOX", uid, d))
	assert m.text == "เนื้อหา 7"
	# all but the large one are prefetched, and the large one is not tried again
	ui.until(lambda: sum(w.cache.hasBody("INBOX", 1, i["uid"]) for i in items) == 7)
	ui.until(lambda: w.cache.state("INBOX").entries["AA/5="]["size"])
	assert w.cache.wanted("INBOX", 2 ** 21) == []
	m, e = ui.wait(lambda d: w.message("INBOX", "AA/5=", d))
	assert not e and m.subject == "เรื่อง5"
	_r, e = ui.wait(lambda d: w.setFlag("INBOX", [uid], "\\Flagged", True, d))
	assert fake.mail[uid]["flag"]["flagStatus"] == "flagged"
	moved, e = ui.wait(lambda d: w.move("INBOX", [uid, items[1]["uid"]], None, d, "trash"))
	assert fake.mail[uid]["_f"] == "F2" and len(w.cache.state("INBOX").entries) == 6
	_r, e = ui.wait(lambda d: w.moveBack(moved, d))
	assert not e and fake.mail[uid]["_f"] == "F1" and len(w.cache.state("INBOX").entries) == 8
	r, e = ui.wait(lambda d: w.search("INBOX", {"subject": "เรื่อง3", "everywhere": True}, d))
	assert [x["uid"] for x in r["entries"]] == ["AA/3="] and not r["local"]
	r, e = ui.wait(lambda d: w.search("INBOX", {"unread": True}, d))
	assert r["count"] == 4
	msg = mime.build(a, [("", "a@x.com")], [], [("", "ลับ@x.com"), ("", "b@x.com")], "ห", "ข้อความ")
	s.outbox.add(a["id"], msg, ["a@x.com", "b@x.com"], 0, {"subject": "ห"})
	ui.until(lambda: sent)
	assert sent[0][1] is None
	got = mime.Message(fake.sent[0][1])
	assert got.text == "ข้อความ" and got._first("Bcc") == "b@x.com" and got.to == [("", "a@x.com")]
	assert not s.logs
	s.terminate()


def test_large(fake):
	a = account()
	files = [("เล็ก.txt", "text/plain", b"small"), ("ใหญ่.bin", "application/octet-stream", b"z" * 7000000)]
	msg = mime.build(a, [("", "a@x.com")], [], [], "ใหญ่", "เนื้อ", files, "<o@x>", "")
	graph.send(lambda force=False: "T1", ["a@x.com", "bcc@x.com"], msg.as_bytes())
	steps = [x[0] for x in fake.sent]
	assert steps == ["/me/messages", "POST/attachments", "POST/attachments/createUploadSession", "POST/send"]
	light = mime.Message(fake.sent[0][1])
	assert light.text == "เนื้อ" and light.subject == "ใหญ่" and light._first("In-Reply-To") == "<o@x>" and light._first("Bcc") == "bcc@x.com" and not light.attachments
	assert base64.b64decode(fake.sent[1][1]["contentBytes"]) == b"small" and fake.sent[1][1]["name"] == "เล็ก.txt"
	assert sum(n for _r, n in fake.uploads) == 7000000 and fake.uploads[-1][0].endswith("-6999999/7000000")


def test_errors(fake):
	tokens = []

	def get(force=False):
		tokens.append(force)
		return "T1" if force else "old"
	graph.Connection({}, get)
	assert tokens == [False, True]
	c = graph.Client(lambda force=False: "T1")
	fake.fail = [(429, [("Retry-After", "0")]), (503, [("Retry-After", "0")])]
	assert c.json("GET", "/me/mailFolders/inbox")["id"] == "F1"
	for fail, repeat, code in (((403, []), True, "rejected"), ((500, []), False, "unsure"), ((500, []), True, "network")):
		fake.fail = [fail]
		with pytest.raises(MailError) as e:
			c.request("GET", "/me/mailFolders/inbox", repeat=repeat)
		assert e.value.code == code
	with pytest.raises(MailError) as e:
		graph.Client(lambda force=False: "bad").json("GET", "/me/mailFolders/inbox")
	assert e.value.code == "need_login"
	with pytest.raises(MailError):
		c.json("GET", "https://evil.example/v1.0/x")
	with pytest.raises(MailError) as e:
		c.request("GET", "/me/messages/none/$value")
	assert e.value.code == "gone"
