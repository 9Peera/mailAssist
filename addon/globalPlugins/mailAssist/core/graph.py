# MailAssist - Microsoft Graph connection
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

"""Same methods as imap.Connection, so the worker does not care which one it uses.

Works where IMAP or SMTP AUTH is turned off. The inbox keeps the name INBOX used elsewhere;
every other folder is known by its Graph id."""

import base64
import calendar
import datetime
import email
import email.policy
import http.client
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from . import mime
from .errors import MailError
from .imap import MAX_MESSAGE, networkError, sslContext

BASE = "https://graph.microsoft.com/v1.0"
TIMEOUT = 40
SMALL = 2900000  # Graph accepts about 4 MB per request, and base64 adds a third
CHUNK = 320 * 1024 * 10  # upload pieces must be multiples of 320 KB
_SELECT = "id,subject,from,toRecipients,receivedDateTime,isRead,flag,hasAttachments,internetMessageId"
_KNOWN = (("inbox", "inbox"), ("sentitems", "sent"), ("drafts", "drafts"), ("deleteditems", "trash"), ("junkemail", "junk"),
	("archive", "archive"))


def _time(text):
	m = re.match(r"(\d+)-(\d+)-(\d+)T(\d+):(\d+):(\d+)", text or "")
	return calendar.timegm(tuple(map(int, m.groups())) + (0, 0, 0)) if m else 0


def _iso(stamp):
	return datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _person(value):
	a = (value or {}).get("emailAddress") or {}
	return [mime.decodeHeader(a.get("name")), a.get("address") or ""]


def _entry(m):
	flags = (["\\Seen"] if m.get("isRead") else []) + (
		["\\Flagged"] if (m.get("flag") or {}).get("flagStatus") == "flagged" else [])
	return {"uid": m["id"], "flags": flags, "subject": mime.decodeHeader(m.get("subject")), "from": _person(m.get("from")),
		"to": [_person(p) for p in (m.get("toRecipients") or [])[:20]], "date": _time(m.get("receivedDateTime")), "size": 0,
		"att": bool(m.get("hasAttachments")), "mid": m.get("internetMessageId") or ""}


def _quote(value):
	return urllib.parse.quote(value, safe="")


class Client:
	"""HTTP with sign-in, waiting when Microsoft asks for it, and translated errors."""

	def __init__(self, getToken, base=None):
		self._getToken = getToken  # getToken(force) -> access token
		self._base = base or BASE
		self._opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=sslContext()))

	def request(self, method, path, body=None, ctype="application/json", headers=None, limit=MAX_MESSAGE, repeat=True):
		"""Returns bytes. With repeat=False a lost connection is reported as 'unsure'."""
		url = path if path.startswith("https://") or path.startswith(self._base) else self._base + path
		if not url.startswith(self._base + "/"):
			raise MailError("server", "unexpected address")  # never send the token elsewhere
		if body is not None and not isinstance(body, bytes):
			body = json.dumps(body).encode("utf-8")
		force = False
		for attempt in range(4):
			req = urllib.request.Request(url, data=body, method=method)
			req.add_header("Authorization", "Bearer " + self._getToken(force))
			req.add_header("Prefer", 'IdType="ImmutableId"')
			if body is not None:
				req.add_header("Content-Type", ctype)
			for k, v in (headers or {}).items():
				req.add_header(k, v)
			try:
				with self._opener.open(req, timeout=TIMEOUT) as resp:
					data = resp.read(limit + 1)
				if len(data) > limit:
					raise MailError("too_large")
				return data
			except urllib.error.HTTPError as e:
				code, detail = self._error(e)
				if e.code == 401 and not force:
					force = True
					continue
				if e.code in (429, 503, 504) and attempt < 3 and (repeat or e.code == 429):
					try:
						wait = int(e.headers.get("Retry-After") or 2 ** attempt)
					except ValueError:
						wait = 5
					if wait <= 30:
						time.sleep(wait)
						continue
				raise self._translate(e.code, code, detail, repeat)
			except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
				reason = getattr(e, "reason", e)
				if isinstance(reason, ssl.SSLCertVerificationError):
					raise networkError(reason)
				if not repeat:
					raise MailError("unsure", str(reason))
				raise MailError("network", str(reason))
		raise MailError("need_login")

	@staticmethod
	def _error(e):
		try:
			info = json.loads(e.read(100000)).get("error", {})
			return str(info.get("status") or info.get("code", "")), str(info.get("message", ""))
		except (ValueError, AttributeError, OSError, http.client.HTTPException):
			return "", ""

	@staticmethod
	def _translate(status, code, detail, repeat):
		text = ("%s %s" % (code, detail)).strip() or "HTTP %d" % status
		if status == 401:
			return MailError("need_login", text)
		if code == "MailboxNotEnabledForRESTAPI":
			return MailError("no_mailbox", text)
		if status == 404:
			return MailError("gone", text)
		if status == 413:
			return MailError("too_large", text)
		if status == 429:
			return MailError("network", text)
		if status >= 500:
			return MailError("network" if repeat else "unsure", text)
		return MailError("rejected", text)

	def json(self, method, path, body=None, headers=None):
		data = self.request(method, path, body, headers=headers)
		try:
			return json.loads(data) if data else {}
		except ValueError:
			raise MailError("server", "not JSON")

	def pages(self, path, count, headers=None):
		found = []
		while path and len(found) < count:
			answer = self.json("GET", path, headers=headers)
			found += answer.get("value", [])
			path = answer.get("@odata.nextLink")
		return found[:count]


class Connection:
	gmail = False

	def __init__(self, account, getToken):
		self.client = Client(getToken)
		self.folder = None
		self.uidValidity = 1
		self.exists = 0
		self._fetched = {}
		self.client.json("GET", "/me/mailFolders/inbox?$select=id")  # proves that the sign-in works

	def close(self):
		pass

	def interrupt(self):
		pass

	def call(self, fn, *args):
		return fn(self, *args)

	@staticmethod
	def _path(raw):
		return "/me/mailFolders/" + ("inbox" if raw.upper() == "INBOX" else _quote(raw))

	# ------------------------------------------------------------ folders

	def folders(self):
		answer = self.client.json("POST", "/$batch", {"requests": [
			{"id": role, "method": "GET", "url": "/me/mailFolders/%s?$select=id" % name} for name, role in _KNOWN]})
		roles = {r["body"]["id"]: r["id"] for r in answer.get("responses", []) if r.get("status") == 200 and "id" in (r.get("body") or {})}
		result = []

		def walk(path, prefix, depth):
			for f in self.client.pages(path + "?$top=100&$select=id,displayName,childFolderCount", 500):
				role = roles.get(f["id"], "")
				name = prefix + f["displayName"]
				result.append({"raw": "INBOX" if role == "inbox" else f["id"], "name": name, "role": role, "select": True})
				if f.get("childFolderCount") and depth < 5:
					walk("/me/mailFolders/%s/childFolders" % _quote(f["id"]), name + "/", depth + 1)
		walk("/me/mailFolders", "", 0)
		return result

	def select(self, raw, readOnly=False):
		answer = self.client.json("GET", self._path(raw) + "?$select=id,totalItemCount")
		self.folder = raw
		self.exists = int(answer.get("totalItemCount") or 0)

	def ensure(self, raw, uidValidity=None, readOnly=False):
		self.folder = raw  # messages are addressed by id alone

	# ------------------------------------------------------------ messages

	def firstSince(self, stamp):
		answer = self.client.json("GET", self._path(self.folder) + "/messages?$top=1&$select=id&$count=true&$filter="
			+ urllib.parse.quote("receivedDateTime ge " + _iso(stamp)))
		count = int(answer.get("@odata.count") or 0)
		return max(1, self.exists - count + 1) if count else None

	def window(self, count):
		rows = self.client.pages(self._path(self.folder) + "/messages?$orderby=" + urllib.parse.quote("receivedDateTime desc")
			+ "&$top=%d&$select=%s" % (min(count, 200), _SELECT), count)
		self._fetched = {m["id"]: _entry(m) for m in rows}
		return {uid: e["flags"] for uid, e in self._fetched.items()}

	def entries(self, uids):
		result = []
		for uid in uids:
			entry = self._fetched.get(uid)
			if entry is None:
				entry = _entry(self.client.json("GET", "/me/messages/%s?$select=%s" % (_quote(uid), _SELECT)))
			result.append(entry)
		return result

	def raw(self, uid, limit=MAX_MESSAGE):
		return self.client.request("GET", "/me/messages/%s/$value" % _quote(uid), limit=limit)

	def setFlag(self, uids, flag, on):
		body = {"\\Seen": {"isRead": on}, "\\Flagged": {"flag": {"flagStatus": "flagged" if on else "notFlagged"}}}.get(flag)
		if body:  # Outlook records answered and forwarded by itself
			for uid in uids:
				self.client.json("PATCH", "/me/messages/" + _quote(uid), body)

	def move(self, uids, target):
		"""Returns the ids in the new folder."""
		moved = []
		for uid in uids:
			answer = self.client.json("POST", "/me/messages/%s/move" % _quote(uid), {"destinationId": "inbox" if target.upper() == "INBOX" else target})
			moved.append(answer.get("id") or uid)
		return moved

	# ------------------------------------------------------------ categories (Gmail: labels)

	def labels(self, uid, folders):
		"""(all names, names on this message)"""
		rows = self.client.pages("/me/outlook/masterCategories", 200)
		mine = self.client.json("GET", "/me/messages/%s?$select=categories" % _quote(uid)).get("categories", [])
		return sorted({c["displayName"] for c in rows} | set(mine)), mine

	def setLabels(self, uids, add, remove):
		for uid in uids:
			path = "/me/messages/" + _quote(uid)
			now = self.client.json("GET", path + "?$select=categories").get("categories", [])
			self.client.json("PATCH", path, {"categories": [c for c in now if c not in remove] + [c for c in add if c not in now]})

	# ------------------------------------------------------------ search

	def search(self, query):
		"""Newest first. Fills the entry cache used by entries()."""
		words = []
		for prefix, field in (("from:", "from"), ("subject:", "subject"), ("", "text")):
			for word in re.sub(r'["\\():]', " ", query.get(field, "")).split():
				words.append(prefix + word)
		if query.get("attachment"):
			words.append("hasAttachments:true")
		place = "/me" if query.get("everywhere") else self._path(self.folder)
		if words:
			if query.get("since"):
				words.append("received>=" + time.strftime("%Y-%m-%d", time.gmtime(query["since"])))
			# Search is reported not to work together with immutable ids, so ask for normal ones and translate
			rows = self.client.pages(place + "/messages?$top=100&$select=%s&$search=%s" % (_SELECT,
				urllib.parse.quote('"%s"' % " AND ".join(words))), 250, {"Prefer": 'IdType="RestId"'})
			self._translate(rows)
		else:
			tests = ["receivedDateTime ge " + _iso(query.get("since") or 0)]
			if query.get("unread"):
				tests.append("isRead eq false")
			if query.get("flagged"):
				tests.append("flag/flagStatus eq 'flagged'")
			rows = self.client.pages(place + "/messages?$top=100&$select=%s&$orderby=%s&$filter=%s" % (_SELECT,
				urllib.parse.quote("receivedDateTime desc"), urllib.parse.quote(" and ".join(tests))), 250)
		found = [_entry(m) for m in rows]
		found = [e for e in found if not (query.get("unread") and "\\Seen" in e["flags"])
			and not (query.get("flagged") and "\\Flagged" not in e["flags"])
			and not (query.get("since") and e["date"] < query["since"])]
		found.sort(key=lambda e: e["date"], reverse=True)
		self._fetched = {e["uid"]: e for e in found}
		return [e["uid"] for e in found]

	def _translate(self, rows):
		if not rows:
			return
		try:
			answer = self.client.json("POST", "/me/translateExchangeIds", {"inputIds": [m["id"] for m in rows],
				"sourceIdType": "restId", "targetIdType": "restImmutableEntryId"})
			ids = {x["sourceId"]: x["targetId"] for x in answer.get("value", []) if x.get("targetId")}
		except MailError as e:
			if e.code == "network":
				raise
			return  # normal ids also work until the message is moved
		for m in rows:
			m["id"] = ids.get(m["id"], m["id"])


# ---------------------------------------------------------------- sending

def send(getToken, recipients, data):
	"""Outlook files the copy in Sent Items. Returns {} because Graph does not refuse single addresses."""
	client = Client(getToken)
	msg = email.message_from_bytes(data, policy=email.policy.SMTP.clone(refold_source="none"))
	listed = {a.lower() for h in ("To", "Cc") for _n, a in mime.parseAddresses(", ".join(str(v) for k, v in msg.raw_items() if k == h))}
	bcc = [r for r in recipients if r.lower() not in listed]
	if bcc:
		data = b"Bcc: " + ",\r\n ".join(bcc).encode("utf-8") + b"\r\n" + data
	if len(data) < SMALL:
		client.request("POST", "/me/sendMail", base64.b64encode(data), "text/plain", repeat=False)
		return {}
	_sendLarge(client, data)
	return {}


def _sendLarge(client, data):
	"""Create a draft without its files, upload them in pieces, then send the draft."""
	msg = email.message_from_bytes(data, policy=email.policy.SMTP)
	files = [(p.get_filename() or "attachment", p.get_content_type(), p.get_payload(decode=True) or b"") for p in msg.iter_attachments()]
	body = msg.get_body(("plain",))
	light = email.message.EmailMessage(policy=email.policy.SMTP)
	for k, v in msg.items():
		if not k.lower().startswith("content-") and k.lower() != "mime-version":
			light[k] = v
	light.set_content(body.get_content() if body else "", charset="utf-8")
	draft = json.loads(client.request("POST", "/me/messages", base64.b64encode(light.as_bytes()), "text/plain"))
	path = "/me/messages/" + _quote(draft["id"])
	try:
		for name, ctype, content in files:
			if len(content) < SMALL:
				client.json("POST", path + "/attachments", {"@odata.type": "#microsoft.graph.fileAttachment", "name": name,
					"contentType": ctype, "contentBytes": base64.b64encode(content).decode("ascii")})
			else:
				session = client.json("POST", path + "/attachments/createUploadSession", {"AttachmentItem": {
					"attachmentType": "file", "name": name, "size": len(content), "contentType": ctype}})
				_upload(client, session["uploadUrl"], content)
	except (MailError, KeyError) as e:
		try:
			client.request("DELETE", path)
		except MailError:
			pass
		raise e if isinstance(e, MailError) else MailError("server", str(e))
	client.request("POST", path + "/send", b"", repeat=False)


def _upload(client, url, content):
	if not url.startswith("https://") and not url.startswith(BASE):
		raise MailError("server", "unexpected upload address")
	for start in range(0, len(content), CHUNK):
		piece = content[start:start + CHUNK]
		# The address already carries its own permission: the token must not be added
		req = urllib.request.Request(url, data=piece, method="PUT", headers={"Content-Type": "application/octet-stream",
			"Content-Range": "bytes %d-%d/%d" % (start, start + len(piece) - 1, len(content))})
		try:
			with client._opener.open(req, timeout=120) as resp:
				resp.read()
		except urllib.error.HTTPError as e:
			raise MailError("network" if e.code >= 500 or e.code == 429 else "rejected", "HTTP %d" % e.code)
		except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
			raise MailError("network", str(e))
