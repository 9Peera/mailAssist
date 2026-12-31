# MailAssist - IMAP connection
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import base64
import calendar
import datetime
import re
import socket
import ssl
import time

from ..lib import imaplib
from . import mime
from .errors import MailError

TIMEOUT = 30
MAX_MESSAGE = 80 * 1024 * 1024


def sslContext():
	"""Checks the certificate chain and the server name, for every connection MailAssist makes."""
	context = ssl.create_default_context()
	# Python 3.13 also refuses trusted authorities whose certificate has a formal flaw, such as Basic
	# Constraints not marked critical. Antivirus programs, company networks and older mail servers have
	# them, and browsers accept them. Trust and server name are still checked.
	context.verify_flags &= ~ssl.VERIFY_X509_STRICT
	try:  # Windows downloads missing root certificates only on demand, so add Mozilla's list
		import certifi
		context.load_verify_locations(certifi.where())
	except Exception:
		pass
	return context


def networkError(e):
	if isinstance(e, ssl.SSLCertVerificationError):
		return MailError("certificate", str(e))
	return MailError("network", str(e))


# ---------------------------------------------------------------- folder names (modified UTF-7)

def decodeName(raw):
	def part(m):
		body = m.group(1)
		if not body:
			return "&"
		b64 = body.replace(",", "/")
		return base64.b64decode(b64 + "=" * (-len(b64) % 4)).decode("utf-16-be", "replace")
	try:
		return re.sub(r"&([^-]*)-", part, raw)
	except ValueError:
		return raw


def encodeName(name):
	def part(m):
		b64 = base64.b64encode(m.group(0).encode("utf-16-be")).rstrip(b"=").decode("ascii")
		return "&%s-" % b64.replace("/", ",")
	return re.sub(r"[^\x20-\x7e]+", part, name.replace("&", "&-"))


def quote(raw):
	return '"%s"' % raw.replace("\\", "\\\\").replace('"', '\\"')


ROLES = {"\\inbox": "inbox", "\\sent": "sent", "\\drafts": "drafts", "\\trash": "trash", "\\junk": "junk", "\\all": "all",
	"\\archive": "archive", "\\flagged": "flagged", "\\important": "important"}
_NAMES = {
	"sent": ("sent", "sent items", "sent mail", "sent messages", "จดหมายที่ส่ง", "รายการที่ส่ง", "รายการที่ถูกส่ง"),
	"drafts": ("drafts", "draft", "แบบร่าง", "ร่างจดหมาย"),
	"trash": ("trash", "deleted items", "deleted messages", "deleted", "รายการที่ถูกลบ", "รายการที่ลบ", "ถังขยะ"),
	"junk": ("junk", "spam", "junk email", "junk e-mail", "bulk mail", "bulk", "อีเมลขยะ", "จดหมายขยะ", "สแปม"),
	"archive": ("archive", "archives", "เก็บถาวร", "ที่เก็บถาวร"),
}
_LIST = re.compile(rb'^\(([^)]*)\) (?:"((?:[^"\\]|\\.)*)"|NIL) ?(.*)$', re.S)


def parseList(items):
	"""LIST response -> [{'raw', 'name', 'role', 'select'}]"""
	folders = []
	for item in items:
		if not item:
			continue
		if isinstance(item, tuple):
			head, literal = item[0], item[1]
			m = _LIST.match(re.sub(rb"\{\d+\+?\}$", b"", head))
			raw = literal
		else:
			m = _LIST.match(item)
			raw = m.group(3) if m else b""
			if raw[:1] == b'"':
				raw = re.sub(rb"\\(.)", rb"\1", raw[1:-1])
		if not m or not raw:
			continue
		flags = m.group(1).decode("ascii", "replace").lower().split()
		delimiter = (m.group(2) or b"").decode("ascii", "replace").replace("\\\\", "\\")
		text = raw.decode("utf-8", "replace")
		name = decodeName(text)
		if delimiter and delimiter != "/":
			name = name.replace(delimiter, "/")
		role = next((ROLES[f] for f in flags if f in ROLES), "")
		if text.upper() == "INBOX":
			role = "inbox"
		folders.append({"raw": text, "name": name, "role": role,
			"select": "\\noselect" not in flags and "\\nonexistent" not in flags})
	have = {f["role"] for f in folders}
	for role, names in _NAMES.items():
		if role in have:
			continue
		for f in folders:
			short = f["name"].lower()
			short = short[6:] if short.startswith("inbox/") else short
			if not f["role"] and f["select"] and short in names:
				f["role"] = role
				break
	return folders


# ---------------------------------------------------------------- FETCH parsing

_LITERAL = re.compile(rb"(BODY\[[^\]]*\](?:<\d+>)?|RFC822) \{\d+\}$", re.I)


def groupFetch(items):
	"""imaplib splits one FETCH answer at every literal; put each message together again."""
	groups = []
	for item in items or ():
		if not item:
			continue
		head = item[0] if isinstance(item, tuple) else item
		if re.match(rb"^\d+ \(", head) or not groups:
			groups.append({"text": b"", "literals": {}})
		g = groups[-1]
		if isinstance(item, tuple):
			m = _LITERAL.search(head)
			if m:
				g["literals"][m.group(1).upper().split(b"<")[0]] = item[1]
				g["text"] += head[:m.start()] + b" "
			else:  # literal inside BODYSTRUCTURE, for example a file name
				g["text"] += re.sub(rb"\{\d+\}$", b'""', head)
		else:
			g["text"] += head
	return groups


def _uid(g):
	m = re.search(rb"\bUID (\d+)", g["text"])
	return int(m.group(1)) if m else None


def _flags(g):
	m = re.search(rb"\bFLAGS \(([^)]*)\)", g["text"])
	return m.group(1).decode("ascii", "replace").split() if m else []


_HEADERS = "BODY.PEEK[HEADER.FIELDS (DATE FROM TO CC SUBJECT MESSAGE-ID)]"


def parseEntry(g):
	uid = _uid(g)
	if uid is None:
		return None
	raw = next((v for k, v in g["literals"].items() if k.startswith(b"BODY[HEADER")), b"")
	msg = mime.Message(raw + b"\r\n")
	stamp = 0
	m = re.search(rb'INTERNALDATE "([^"]+)"', g["text"])
	if m:
		try:
			parsed = datetime.datetime.strptime(_englishDate(m.group(1).decode("ascii").strip()), "%d-%m-%Y %H:%M:%S %z")
			stamp = calendar.timegm(parsed.utctimetuple())
		except ValueError:
			pass
	size = re.search(rb"RFC822\.SIZE (\d+)", g["text"])
	structure = g["text"].lower()
	return {
		"uid": uid, "flags": _flags(g), "subject": msg.subject, "from": list(msg.sender),
		"to": [list(a) for a in msg.to[:20]], "date": stamp or msg.date, "size": int(size.group(1)) if size else 0,
		"att": b'"attachment"' in structure, "mid": msg.messageId,
	}


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _englishDate(text):
	# strptime's %b follows the system locale, which is Thai on many computers
	for i, month in enumerate(_MONTHS, 1):
		text = text.replace("-%s-" % month, "-%02d-" % i)
	return text


def imapDate(stamp):
	t = time.localtime(stamp)
	return "%02d-%s-%04d" % (t.tm_mday, _MONTHS[t.tm_mon - 1], t.tm_year)


class Connection:
	"""One signed-in IMAP connection. Used only from its account's worker thread."""

	def __init__(self, account, credentials):
		host, port, security = account["imap"]
		self.folder = None
		self.uidValidity = None
		self.exists = 0
		self._readOnly = None
		self._oldLogin = account.get("login") == "LOGIN"  # found by service.testAccount
		try:
			if security == "ssl":
				self.m = imaplib.IMAP4_SSL(host, int(port), ssl_context=sslContext(), timeout=TIMEOUT)
			else:
				self.m = imaplib.IMAP4(host, int(port), timeout=TIMEOUT)
				self.m.starttls(sslContext())
		except imaplib.IMAP4.error as e:
			raise MailError("server", str(e))
		except OSError as e:
			raise networkError(e)
		try:
			kind, secret = credentials
			user = account["username"]
			try:
				self._login(user, kind, secret)
			except MailError as e:
				# Apple: some iCloud mailboxes want only the part before @
				if e.code != "auth" or account.get("provider") != "icloud" or "@" not in user:
					raise
				self._login(user.partition("@")[0], kind, secret)
			caps = self.m.capability()[1]
			self.caps = set((caps[0] or b"").decode("ascii", "replace").upper().split())
			if "ID" in self.caps:
				self._id()
		except BaseException:
			self.close()
			raise
		self.gmail = "X-GM-EXT-1" in self.caps
		self.issuer = self._issuer()

	def _issuer(self):
		"""Who vouches for the server. An antivirus or company name here means that it reads the connection."""
		try:
			names = dict(x[0] for x in self.m.sock.getpeercert()["issuer"])
			return names.get("organizationName", "")  # the common name could be a private domain
		except (AttributeError, KeyError, TypeError, ValueError, OSError):
			return ""

	def _login(self, user, kind, secret):
		try:
			if kind == "token":
				first = [("user=%s\x01auth=Bearer %s\x01\x01" % (user, secret)).encode("utf-8")]
				# After a refusal the server sends its reason and expects an empty answer
				self.m.authenticate("XOAUTH2", lambda _challenge: first.pop() if first else b"")
			else:
				if not secret:
					raise MailError("auth")
				blob = ("\0%s\0%s" % (user, secret)).encode("utf-8")
				if "AUTH=PLAIN" in self.m.capabilities and not self._oldLogin:
					self.m.authenticate("PLAIN", lambda _challenge: blob)
				else:
					self.m.login(user, secret)
		except self.m.abort as e:
			raise MailError("network", str(e))
		except self.m.error as e:
			text = str(e)
			low = text.lower()
			if "not enabled for imap" in low or "imap access is disabled" in low or "imap is disabled" in low \
				or "connected but not" in low or "authenticated but not connected" in low:
				raise MailError("imap_disabled", text)
			raise MailError("auth", text)
		except UnicodeEncodeError:
			raise MailError("auth", "non-ASCII password")
		except OSError as e:
			raise networkError(e)

	def _id(self):
		try:
			self.m.xatom("ID", '("name" "MailAssist")')
		except self.m.error:
			pass

	def close(self):
		try:
			self.m.shutdown()
		except Exception:
			pass

	def interrupt(self):
		"""Called from another thread: wake a waiting read. Only the worker itself may close the connection."""
		try:
			# SSLSocket.shutdown would drop the TLS object that the worker is reading from
			socket.socket.shutdown(self.m.sock, socket.SHUT_RDWR)
		except (OSError, AttributeError):
			pass

	def _ok(self, answer, code="server"):
		status, data = answer
		if status != "OK":
			detail = b" ".join(d for d in data if isinstance(d, bytes)).decode("utf-8", "replace")
			raise MailError(code, detail)
		return data

	def call(self, fn, *args):
		"""Run fn(self, *args) and translate low-level errors."""
		try:
			return fn(self, *args)
		except self.m.abort as e:
			raise MailError("network", str(e))
		except self.m.error as e:
			raise MailError("server", str(e))
		except socket.timeout as e:
			raise MailError("network", str(e))
		except OSError as e:
			raise networkError(e)

	# ------------------------------------------------------------ Gmail labels

	def labels(self, uid, folders):
		"""(all names, names on this message). The label of the open folder itself is not reported by Gmail."""
		if not self.gmail:
			raise MailError("unsupported")
		text = b""
		for item in self._ok(self.m.uid("FETCH", str(uid), "(UID X-GM-LABELS)")):
			# A name can come as a literal: put it back in quotes
			text += re.sub(rb"\{\d+\}$", b"", item[0]) + quote(item[1].decode("utf-8", "replace")).encode("utf-8") if isinstance(item, tuple) else item or b""
		m = re.search(rb'X-GM-LABELS \(((?:"(?:[^"\\]|\\.)*"|[^()"])*)\)', text)
		mine = []
		for quoted, atom in re.findall(rb'"((?:[^"\\]|\\.)*)"|([^\s"]+)', m.group(1) if m else b""):
			raw = re.sub(rb"\\(.)", rb"\1", quoted) if quoted else atom
			if not raw.startswith(b"\\"):  # \Inbox, \Sent and so on are not the user's labels
				mine.append(decodeName(raw.decode("utf-8", "replace")))
		names = {f["name"] for f in folders if not f["role"] and not f["name"].startswith(("[Gmail]", "[Google Mail]"))}
		return sorted(names | set(mine)), mine

	def setLabels(self, uids, add, remove):
		if not self.gmail:
			raise MailError("unsupported")
		ids = ",".join(map(str, uids))
		for sign, names in (("+", add), ("-", remove)):
			if names:
				self._ok(self.m.uid("STORE", ids, sign + "X-GM-LABELS.SILENT", "(%s)" % " ".join(quote(encodeName(n)) for n in names)), "rejected")

	# ------------------------------------------------------------ operations

	def folders(self):
		try:
			if "SPECIAL-USE" in self.caps and "LIST-EXTENDED" in self.caps:
				self.m.literal = None
				typ, _d = self.m._simple_command("LIST", '""', '"*"', "RETURN (SPECIAL-USE)")
				data = self.m._untagged_response(typ, _d, "LIST")
				found = parseList(self._ok(data))
				if found:
					return found
		except self.m.abort:
			raise
		except (self.m.error, MailError):
			pass
		return parseList(self._ok(self.m.list()))

	def select(self, raw, readOnly=False):
		"""Always asks the server again, so the message count is current."""
		data = self._ok(self.m.select(quote(raw), readonly=readOnly), "no_folder")
		self.folder = raw
		self._readOnly = readOnly
		self.exists = int(data[0] or 0)
		validity = self.m.response("UIDVALIDITY")[1]
		self.uidValidity = int(validity[0]) if validity and validity[0] else 0

	def ensure(self, raw, uidValidity=None, readOnly=False):
		if self.folder != raw or (self._readOnly and not readOnly):
			self.select(raw, readOnly)
		if uidValidity and self.uidValidity and uidValidity != self.uidValidity:
			raise MailError("gone")

	def firstSince(self, stamp):
		"""Sequence number of the first message received since stamp, or None."""
		data = self._ok(self.m.search(None, "SINCE", imapDate(stamp)))
		numbers = [int(n) for n in (data[0] or b"").split()]
		return min(numbers) if numbers else None

	def window(self, count):
		"""{uid: flags} for the newest count messages."""
		if not self.exists:
			return {}
		start = max(1, self.exists - count + 1)
		data = self._ok(self.m.fetch("%d:*" % start, "(UID FLAGS)"))
		return {_uid(g): _flags(g) for g in groupFetch(data) if _uid(g)}

	def entries(self, uids):
		result = []
		uids = sorted(uids, reverse=True)
		for i in range(0, len(uids), 50):
			data = self._ok(self.m.uid("FETCH", ",".join(map(str, uids[i:i + 50])),
				"(UID FLAGS INTERNALDATE RFC822.SIZE BODYSTRUCTURE %s)" % _HEADERS))
			for g in groupFetch(data):
				try:
					entry = parseEntry(g)
				except Exception:
					uid = _uid(g)
					entry = uid and {"uid": uid, "flags": _flags(g), "subject": "", "from": ["", ""], "to": [], "date": 0,
						"size": 0, "att": False, "mid": ""}
				if entry and g["literals"]:
					result.append(entry)
		return result

	def raw(self, uid, limit=MAX_MESSAGE):
		data = self._ok(self.m.uid("FETCH", str(uid), "(UID RFC822.SIZE)"))
		m = re.search(rb"RFC822\.SIZE (\d+)", b" ".join(d for d in data if isinstance(d, bytes)))
		if not m:
			raise MailError("gone")
		if int(m.group(1)) > limit:
			raise MailError("too_large")
		data = self._ok(self.m.uid("FETCH", str(uid), "(UID BODY.PEEK[])"))
		for g in groupFetch(data):
			if b"BODY[]" in g["literals"]:
				return g["literals"][b"BODY[]"]
		raise MailError("gone")

	def setFlag(self, uids, flag, on):
		self._ok(self.m.uid("STORE", ",".join(map(str, uids)), "+FLAGS.SILENT" if on else "-FLAGS.SILENT", "(%s)" % flag))

	def move(self, uids, target):
		"""Never expunges anything except these messages. Returns the new uids when the server tells them."""
		ids = ",".join(map(str, uids))
		self.m.untagged_responses.pop("COPYUID", None)
		if "MOVE" in self.caps:
			self._ok(self.m.uid("MOVE", ids, quote(target)), "rejected")
			return self._copied(uids)
		self._ok(self.m.uid("COPY", ids, quote(target)), "rejected")
		new = self._copied(uids)
		self.setFlag(uids, "\\Deleted", True)
		if "UIDPLUS" in self.caps:
			self._ok(self.m.uid("EXPUNGE", ids))
		return new

	def _copied(self, uids):
		"""COPYUID: validity, old uids, new uids"""
		data = self.m.response("COPYUID")[1]
		new = []
		for part in data or ():
			fields = (part or b"").split()
			if len(fields) == 3:
				for piece in fields[2].decode("ascii").split(","):
					a, _colon, b = piece.partition(":")
					new += range(int(a), int(b or a) + 1)
		return new if len(new) == len(uids) else None

	def byMessageId(self, raw, messageId):
		self.ensure(raw)
		return self._search(["HEADER", "MESSAGE-ID", quote(messageId)])

	def append(self, raw, flags, data):
		self._ok(self.m.append(quote(raw), flags, None, data), "rejected")

	def search(self, query):
		"""query: from, subject, text, since, before, unread, flagged, gmail. Returns uids."""
		plain = []
		if query.get("since"):
			plain += ["SINCE", imapDate(query["since"])]
		if query.get("before"):
			plain += ["BEFORE", imapDate(query["before"])]
		if query.get("unread"):
			plain.append("UNSEEN")
		if query.get("flagged"):
			plain.append("FLAGGED")
		texts = [(k, query[f]) for k, f in (("FROM", "from"), ("SUBJECT", "subject"), ("TEXT", "text")) if query.get(f)]
		if self.gmail:
			raw = [query["gmail"]] if query.get("gmail") else []
			names = {"FROM": "from:", "SUBJECT": "subject:", "TEXT": ""}
			raw += [names[k] + '"%s"' % v.replace('"', " ") for k, v in texts]
			if query.get("attachment"):
				raw.append("has:attachment")
			texts = [("X-GM-RAW", " ".join(raw))] if raw else []
		found = None
		# imaplib sends one literal per command, so each Thai text is its own search
		for key, value in texts or [(None, None)]:
			args = list(plain)
			if key is None:
				uids = self._search(args or ["ALL"])
			else:
				uids = self._search(args + [key], value)
			found = uids if found is None else found & uids
			if not found:
				break
		return found or set()

	def _search(self, args, literal=None):
		if literal is not None:
			value = " ".join(literal.split())
			if value.isascii():
				args = args + [quote(value)]
			else:
				self.m.literal = value.encode("utf-8")
				args = ["CHARSET", "UTF-8"] + args
		try:
			answer = self.m.uid("SEARCH", *args)
		finally:
			self.m.literal = None
		if answer[0] != "OK":
			raise MailError("search_charset")
		return {int(n) for n in b" ".join(d for d in answer[1] if d).split()}
