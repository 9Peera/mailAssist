# MailAssist - reading and building messages
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import email
import email.header
import email.policy
import email.utils
import html.parser
import mimetypes
import os
import re
import time
from email.message import EmailMessage

_CHARSETS = {
	"windows-874": "cp874", "x-windows-874": "cp874", "tis-620": "cp874", "tis620": "cp874", "iso-8859-11": "cp874",
	"ks_c_5601-1987": "cp949", "gb2312": "gb18030", "gbk": "gb18030", "x-sjis": "cp932", "iso-8859-8-i": "iso-8859-8",
	"unicode-1-1-utf-7": "utf-7", "us-ascii": "utf-8", "ascii": "utf-8", "iso-8859-1": "cp1252",
}


def decodeBytes(data, charset=None):
	"""Never fails: declared charset, then UTF-8, then Thai Windows."""
	tried = [_CHARSETS.get((charset or "").strip().lower(), charset or ""), "utf-8", "cp874"]
	for cs in tried:
		if not cs:
			continue
		try:
			return data.decode(cs)
		except (LookupError, UnicodeDecodeError, ValueError):
			continue
	return data.decode(tried[0] if tried[0] in ("utf-8", "cp874") else "utf-8", "replace")


def decodeHeader(value):
	if value is None:
		return ""
	value = str(value)
	if any("\udc80" <= c <= "\udcff" for c in value):  # raw 8-bit header
		value = decodeBytes(value.encode("utf-8", "surrogateescape"))
	# Some senders split one Thai character across two encoded words: join the bytes first
	out = []
	pending, pendingCs = b"", None
	try:
		parts = email.header.decode_header(re.sub(r"\r?\n[ \t]*", " ", value))
	except (email.errors.HeaderParseError, ValueError):
		parts = [(value, None)]
	for data, cs in parts:
		if isinstance(data, str):
			data = data.encode("utf-8", "surrogateescape")
			cs = None
		elif cs is None:
			data = data.decode("raw-unicode-escape", "replace").encode("utf-8", "surrogateescape")
		cs = (cs or "utf-8").lower()
		if pending and cs != pendingCs:
			out.append(decodeBytes(pending, pendingCs))
			pending = b""
		pending += data
		pendingCs = cs
	if pending:
		out.append(decodeBytes(pending, pendingCs))
	text = "".join(out)
	# Control and bidirectional override characters can disguise names and addresses
	return re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+", " ", text).strip()


def parseAddresses(value):
	"""[(name, address)]. Addresses are split before decoding, so a comma in a name is safe."""
	if not value:
		return []
	raw = re.sub(r"\r?\n[ \t]*", " ", str(value))
	result = []
	for name, addr in email.utils.getaddresses([raw], strict=False):
		addr = decodeHeader(addr)
		if addr or name:
			result.append((decodeHeader(name), addr))
	return result


def formatAddress(name, addr):
	if not name or name.lower() == addr.lower():
		return addr
	if re.search(r'[,;<>@"()\[\]:\\]', name):
		name = '"%s"' % name.replace("\\", "\\\\").replace('"', '\\"')
	return "%s <%s>" % (name, addr)


_ADDRESS = re.compile(r"^[^\s@<>,;:\"()\[\]\\]+@[^\s@<>,;:\"()\[\]\\]+\.[^\s@<>,;:\"()\[\]\\.]+$")


def splitAddresses(text):
	"""User input ('a@x.com; Name <b@y.com>') -> (valid [(name, addr)], invalid [str])."""
	pieces, cur, quoted = [], "", False
	for ch in text.replace("\n", ","):
		if ch == '"':
			quoted = not quoted
		if ch in ",;" and not quoted:
			pieces.append(cur)
			cur = ""
		else:
			cur += ch
	pieces.append(cur)
	good, bad = [], []
	for piece in (p.strip() for p in pieces):
		if not piece:
			continue
		m = re.match(r'^(.*?)<([^<>]*)>$', piece)
		name, addr = (m.group(1).strip().strip('"').strip(), m.group(2).strip()) if m else ("", piece)
		if _ADDRESS.match(addr):
			if addr.lower() not in (a.lower() for _n, a in good):
				good.append((name.replace('\\"', '"'), addr))
		else:
			bad.append(piece)
	return good, bad


def parseDate(value):
	try:
		return email.utils.parsedate_to_datetime(str(value)).timestamp()
	except (TypeError, ValueError, IndexError, OverflowError, OSError):
		return 0


# ---------------------------------------------------------------- HTML to text

_BLOCK = {"p", "div", "section", "article", "header", "footer", "table", "tr", "ul", "ol", "blockquote", "pre", "center",
	"h1", "h2", "h3", "h4", "h5", "h6", "form", "address", "figure", "main", "nav", "dl", "dt", "dd"}
_SKIP = {"script", "style", "head", "title", "template", "noscript", "object", "svg"}
_VOID = {"br", "img", "hr", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all", re.I)


class _TextMaker(html.parser.HTMLParser):
	def __init__(self):
		super().__init__(convert_charrefs=True)
		self.out = []
		self.links = []
		self._stack = []  # (tag, hidden, quote)
		self._link = None
		self._pre = 0

	def _hidden(self):
		return bool(self._stack) and self._stack[-1][1]

	def _break(self, n=1):
		self.out.append("\n" * n)

	def handle_starttag(self, tag, attrs):
		attrs = dict(attrs)
		hidden = self._hidden() or tag in _SKIP or "hidden" in attrs or bool(_HIDDEN.search(attrs.get("style") or ""))
		if tag not in _VOID:
			# An unclosed <p>, <li>, <td>, <tr> ends where the next one starts
			if tag in ("p", "li", "td", "tr") and self._stack and self._stack[-1][0] == tag:
				self._stack.pop()
				hidden = self._hidden() or bool(_HIDDEN.search(attrs.get("style") or ""))
			self._stack.append((tag, hidden))
		if hidden:
			return
		if tag == "br":
			self._break()
		elif tag == "hr":
			self.out.append("\n----------\n")
		elif tag == "li":
			self.out.append("\n- ")
		elif tag in ("td", "th"):
			self.out.append(" ")
		elif tag == "img":
			alt = (attrs.get("alt") or "").strip()
			if alt:
				self.out.append(alt)
				if self._link is not None:
					self._link[1].append(alt)
		elif tag in _BLOCK:
			self._break(2 if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote") else 1)
		if tag == "pre":
			self._pre += 1
		if tag == "blockquote":
			self.out.append("\x02")
		if tag == "a" and attrs.get("href"):
			self._endLink()
			self._link = (attrs["href"].strip(), [])

	def handle_startendtag(self, tag, attrs):
		self.handle_starttag(tag, attrs)
		if tag not in _VOID:
			self.handle_endtag(tag)

	def _endLink(self):
		if self._link is None:
			return
		href, words = self._link
		self._link = None
		text = " ".join("".join(words).split())
		if re.match(r"(https?|mailto):", href, re.I):
			self.links.append((text or href, href))

	def handle_endtag(self, tag):
		if tag == "a":
			self._endLink()
		index = next((i for i in range(len(self._stack) - 1, -1, -1) if self._stack[i][0] == tag), None)
		if index is None:
			return
		hidden = self._stack[index][1]
		del self._stack[index:]
		if hidden:
			return
		if tag == "pre":
			self._pre = max(0, self._pre - 1)
		if tag == "blockquote":
			self.out.append("\x03")
		if tag in _BLOCK:
			self._break(2 if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote") else 1)

	def handle_data(self, data):
		if self._hidden():
			return
		if not self._pre:
			data = re.sub(r"[ \t\r\n\f]+", " ", data)
		self.out.append(data)
		if self._link is not None:
			self._link[1].append(data)


def _tidy(text):
	text = re.sub(r"[\u200b\ufeff\u00ad\u034f\u2007\u200e\u200f]+", "", text).replace("\u00a0", " ")
	text = "\n".join(line.strip() for line in text.split("\n"))
	return re.sub(r"\n{3,}", "\n\n", text).strip()


def htmlToText(source):
	"""Returns (text, links). Quoted blocks are prefixed with '> ' like plain text mail."""
	maker = _TextMaker()
	try:
		maker.feed(source)
		maker.close()
	except Exception:
		return _tidy(re.sub(r"<[^>]*>", " ", source)), []
	maker._endLink()
	depth, lines = 0, []
	for line in "".join(maker.out).split("\n"):
		opens, closes = line.count("\x02"), line.count("\x03")
		depth += opens
		clean = line.replace("\x02", "").replace("\x03", "").strip()
		lines.append(("> " * depth + clean) if depth and clean else clean)
		depth = max(0, depth - closes)
	return _tidy("\n".join(lines)), maker.links


_URL = re.compile(r"https?://[^\s<>\"'\u0e00-\u0e7f]+", re.I)


def linksInText(text):
	seen, out = set(), []
	for m in _URL.finditer(text):
		url = m.group(0).rstrip(".,;:!?)]}")
		if url not in seen:
			seen.add(url)
			out.append((url, url))
	return out


_QUOTE_START = [re.compile(p, re.I) for p in (
	r"^On\b.{5,200}\bwrote:\s*$",
	r"^(เมื่อ|ในวันที่|วันที่|ใน\s).{5,200}(เขียนว่า|เขียน)\s*[::]?\s*$",
	r"^-{2,}\s*(Original Message|Forwarded message|ข้อความต้นฉบับ|ข้อความเดิม)\s*-{2,}\s*$",
	r"^_{20,}\s*$",
)]
_HEAD_FROM = re.compile(r"^\*?(From|จาก)\s*:\*?\s*\S", re.I)
_HEAD_NEXT = re.compile(r"^\*?(Sent|Date|To|ส่ง|วันที่|ถึง|ส่งเมื่อ)\s*:", re.I)


def splitQuoted(text):
	"""(new text, quoted history). A forwarded message with nothing new keeps everything."""
	lines = text.split("\n")
	for i, line in enumerate(lines):
		s = line.strip()
		cut = s.startswith(">") or any(p.match(s) for p in _QUOTE_START)
		if not cut and i + 1 < len(lines) and len(s) < 200 and not s.endswith(":"):
			# Gmail wraps a long "On ... wrote:" line
			joined = s + " " + lines[i + 1].strip()
			cut = s.startswith(("On ", "เมื่อ", "ในวันที่")) and any(p.match(joined) for p in _QUOTE_START[:2])
		if not cut and _HEAD_FROM.match(s):
			cut = any(_HEAD_NEXT.match(x.strip()) for x in lines[i + 1:i + 3])
		if cut:
			if s.startswith(">") and any(x.strip() and not x.strip().startswith(">") for x in lines[i:]):
				continue  # inline answers between quoted lines: hiding would lose text
			new = "\n".join(lines[:i]).strip()
			return (new, "\n".join(lines[i:]).strip()) if new else (text, "")
	return text, ""


# ---------------------------------------------------------------- parsed message

_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)


def safeFileName(name, fallback="attachment"):
	name = _BAD_NAME.sub("_", name or "").strip(" .")
	if not name:
		name = fallback
	if _RESERVED.match(name):
		name = "_" + name
	stem, ext = os.path.splitext(name)
	return stem[:120] + ext[:20]


DANGEROUS = {
	".exe", ".com", ".scr", ".pif", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp",
	".hta", ".cpl", ".jar", ".lnk", ".reg", ".url", ".scf", ".inf", ".iso", ".img", ".vhd", ".vhdx", ".chm", ".dll",
	".docm", ".xlsm", ".pptm", ".dotm", ".xltm", ".xlam", ".one", ".nvda-addon", ".appx", ".msix", ".application",
	".appinstaller", ".gadget", ".psm1", ".sct", ".settingcontent-ms", ".library-ms", ".search-ms", ".html", ".htm", ".svg",
}


class Attachment:
	def __init__(self, name, contentType, data):
		self.name = name
		self.contentType = contentType
		self.data = data
		self.size = len(data)

	@property
	def dangerous(self):
		return os.path.splitext(self.name)[1].lower() in DANGEROUS


class Message:
	"""Everything the reading window needs, taken from the raw message."""

	def __init__(self, raw):
		self._msg = email.message_from_bytes(raw, policy=email.policy.compat32)
		m = self._msg
		self.subject = decodeHeader(self._first("Subject"))
		self.sender = (parseAddresses(self._first("From")) or [("", "")])[0]
		self.to = self._list("To")
		self.cc = self._list("Cc")
		self.replyTo = self._list("Reply-To")
		self.date = parseDate(self._first("Date"))
		self.messageId = self._id("Message-ID")
		self.references = " ".join(re.findall(r"<[^<>\s]+>", " ".join(self._all("References") or self._all("In-Reply-To"))))
		self.listUnsubscribe = " ".join(self._all("List-Unsubscribe"))
		self.listUnsubscribePost = " ".join(self._all("List-Unsubscribe-Post"))
		# Only the topmost result was written by the user's own provider; lower ones can be forged
		result = re.sub(r"\s+", " ", self._first("Authentication-Results") or "").lower()
		self.authFailed = bool(re.search(r"\bdmarc=fail\b", result))
		self.calendar = ""
		self.html = ""
		self._plain = []
		self._rich = []
		self.attachments = []
		self._walk(m)
		if self.calendar and not any(f.name.lower().endswith(".ics") for f in self.attachments):
			self._attach("invite.ics", "text/calendar", self.calendar.encode("utf-8"))
		self.html = "\n".join(self._rich)
		plain = "\n\n".join(p for p in self._plain if p.strip())
		self.links = []
		if self._rich:
			text, self.links = htmlToText(self.html)
			# Some senders put "view in a browser" only in the plain part
			if not plain.strip() or len(text) > len(plain) * 0.5 or self.links:
				self.text = text or _tidy(plain)
			else:
				self.text = _tidy(plain)
		else:
			self.text = _tidy(plain)
		if not self.links:
			self.links = linksInText(self.text)

	def _all(self, name):
		# Message.get() hides raw 8-bit header text (common in old Thai mail); raw_items() keeps it
		return [str(v) for k, v in self._msg.raw_items() if k.lower() == name.lower()]

	def _first(self, name):
		return next(iter(self._all(name)), None)

	def _list(self, name):
		out = []
		for value in self._all(name):
			out.extend(parseAddresses(value))
		return out

	def _id(self, name):
		m = re.search(r"<[^<>\s]+>", self._first(name) or "")
		return m.group(0) if m else ""

	def _walk(self, part, depth=0):
		if depth > 30:
			return
		ctype = part.get_content_type()
		if part.is_multipart() and ctype != "message/rfc822":
			children = [c for c in part.get_payload() if hasattr(c, "get_content_type")]
			if ctype == "multipart/alternative":
				# Plain and HTML are the same text twice: remember both, use one
				before = len(self._plain), len(self._rich)
				for child in children:
					self._walk(child, depth + 1)
				if len(self._rich) > before[1]:
					self._altPlain = self._plain[before[0]:]
					del self._plain[before[0]:]
					if not htmlToText("\n".join(self._rich[before[1]:]))[0]:
						self._plain.extend(self._altPlain)
				return
			for child in children:
				self._walk(child, depth + 1)
			return
		disposition = part.get_content_disposition()
		name = self._fileName(part)
		if ctype == "message/rfc822":
			inner = part.get_payload()
			data = inner[0].as_bytes() if isinstance(inner, list) and inner else b""
			title = decodeHeader(inner[0].get("Subject")) if data else ""
			self._attach(name or (title or "message") + ".eml", ctype, data)
			return
		data = part.get_payload(decode=True) or b""
		if ctype in ("text/plain", "text/html") and disposition != "attachment" and not name:
			text = decodeBytes(data, part.get_content_charset())
			if ctype == "text/html":
				# A plain part beside an HTML part (not alternative) must not be lost
				if self._plain:
					self._rich.extend("<pre>%s</pre>" % html.escape(p) for p in self._plain)
					self._plain = []
				self._rich.append(text)
			elif self._rich:
				self._rich.append("<pre>%s</pre>" % html.escape(text))
			else:
				self._plain.append(text)
			return
		if ctype == "text/calendar" or name.lower().endswith(".ics"):
			if not self.calendar:
				self.calendar = decodeBytes(data, part.get_content_charset() or "utf-8")
			if not name:
				return
		if part.get("Content-ID") and ctype.startswith("image/") and disposition != "attachment":
			return  # picture inside the HTML body
		self._attach(name or "attachment" + (mimetypes.guess_extension(ctype) or ""), ctype, data)

	def _attach(self, name, ctype, data):
		self.attachments.append(Attachment(safeFileName(name), ctype, data))

	def _fileName(self, part):
		try:
			name = part.get_filename()
		except (LookupError, ValueError, TypeError):
			name = None
		return decodeHeader(name) if name else ""


# ---------------------------------------------------------------- building

def build(account, to, cc, bcc, subject, body, files=(), inReplyTo="", references="", date=None):
	"""files: paths or (name, content type, bytes). Raises OSError when a file cannot be read."""
	msg = EmailMessage(policy=email.policy.SMTP)
	msg["From"] = _headerAddress(account.get("name", ""), account["email"])
	for field, people in (("To", to), ("Cc", cc), ("Bcc", bcc)):
		if people:
			msg[field] = ", ".join(_headerAddress(n, a) for n, a in people)
	msg["Subject"] = " ".join(subject.split())
	msg["Date"] = email.utils.formatdate(date or time.time(), localtime=True)
	# The default domain would be this computer's name, which is private
	msg["Message-ID"] = email.utils.make_msgid(domain=account["email"].rpartition("@")[2] or "localhost")
	if inReplyTo:
		msg["In-Reply-To"] = inReplyTo
		msg["References"] = " ".join((references.split() + [inReplyTo])[-20:]) if inReplyTo not in references else references
	msg.set_content(body.replace("\r\n", "\n").rstrip("\n") + "\n", charset="utf-8")
	for item in files:
		if isinstance(item, str):
			with open(item, "rb") as f:
				data = f.read()
			name = os.path.basename(item)
			ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
		else:
			name, ctype, data = item
		main, _slash, sub = ctype.partition("/")
		if main in ("message", "multipart") or not sub:
			main, sub = "application", "octet-stream"
		msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
	return msg


def _headerAddress(name, addr):
	name = " ".join(name.split())
	if not name:
		return addr
	return '"%s" <%s>' % (name.replace("\\", "\\\\").replace('"', '\\"'), addr)


_ATTACH_WORDS = re.compile(
	r"\battach(ed|ment|ments|ing)?\b|\benclosed\b|แนบไฟล์|ไฟล์แนบ|เอกสารแนบ|แนบมา|แนบเอกสาร|ที่แนบ|ได้แนบ|ตามแนบ|ดังแนบ", re.I)


def mentionsAttachment(text):
	return bool(_ATTACH_WORDS.search(splitQuoted(text)[0]))
