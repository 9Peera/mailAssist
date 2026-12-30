# MailAssist - signs of fraud, one-time codes and unsubscribing
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import re
import urllib.parse

_FREE = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "ymail.com", "icloud.com",
	"proton.me", "protonmail.com", "aol.com", "mail.com", "gmx.com"}


def host(url):
	try:
		return (urllib.parse.urlsplit(url).hostname or "").lower()
	except ValueError:
		return ""


def misleading(text, url):
	"""The link text shows one web address but the link goes to another site."""
	m = re.match(r"^\s*(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?:[/:?#]\S*)?\s*$", text, re.I)
	if not m:
		return False
	shown, real = (h[4:] if h.startswith("www.") else h for h in (m.group(1).lower(), host(url)))
	return bool(real) and real != shown and not real.endswith("." + shown)


def _domain(address):
	return address.rpartition("@")[2].lower()


def check(message, contacts=()):
	"""Reasons for caution as [(code, value, value)]. Facts only: the user decides.

	contacts: [(name, address)] of the user and of people the user has written to."""
	reasons = []
	name, address = message.sender
	low, domain = address.lower(), _domain(address)
	inside = re.search(r"[\w.+-]+@([\w-]+\.)+[a-z]{2,}", name, re.I)
	if inside and inside.group(0).lower() != low:
		reasons.append(("name_address", inside.group(0), address))
	if message.authFailed:
		reasons.append(("auth", domain, ""))
	known = {}
	for n, a in contacts:
		if n:
			known.setdefault(" ".join(n.lower().split()), set()).add(a.lower())
	same = known.get(" ".join(name.lower().split()))
	if same and low not in same and _domain(low) not in {_domain(a) for a in same}:
		reasons.append(("impostor", name, sorted(same)[0]))
	if message.replyTo:
		reply = _domain(message.replyTo[0][1])
		if reply in _FREE and domain not in _FREE:
			reasons.append(("reply", message.replyTo[0][1], address))
	links = 0
	for text, url in message.links:
		h = host(url)
		if misleading(text, url) and not links:
			links += 1
			reasons.append(("link", text[:80], h))
		elif re.fullmatch(r"[\d.]+", h) or ":" in h:
			reasons.append(("ip", h, ""))
		elif h.startswith("xn--") or ".xn--" in h:
			try:
				shown = h.encode("ascii").decode("idna")
			except UnicodeError:
				shown = h
			if not re.search("[\u0e00-\u0e7f]", shown):  # real Thai domains are normal here
				reasons.append(("idn", shown, h))
	for f in message.attachments:
		if f.dangerous:
			reasons.append(("file", f.name, ""))
	return list(dict.fromkeys(reasons))[:6]


# ---------------------------------------------------------------- one-time codes

_WORDS = re.compile(r"\b(otp|code|passcode|pin|verification|verify|one[- ]time)\b|รหัส|ยืนยันตัวตน", re.I)
_CODE = re.compile(r"(?<![\w.,/@#-])(?:[A-Z]{1,2}-)?(\d{3}[ -]\d{3}|\d{4,8})(?![\w/@%-]|[.,]\d)")
_NOT = re.compile(r"(ref\w*|อ้างอิง|โทร|tel|บาท|thb|พ\.ศ\.)\W*(no\.?\W*)?$", re.I)


def findCode(message):
	"""The one-time code in a message, or None. The number closest to a word such as OTP wins."""
	best = None
	for text in (message.subject, message.text[:5000]):
		words = [(m.start(), m.end()) for m in _WORDS.finditer(text)]
		for m in _CODE.finditer(text):
			if _NOT.search(text[max(0, m.start() - 15):m.start()]):
				continue
			value = re.sub(r"\D", "", m.group(1))
			for start, end in words:
				# after the word is more usual than before it
				gap = m.start() - end if m.start() >= end else (start - m.end()) * 2
				if 0 <= gap <= 120:
					rank = gap + (40 if len(value) == 4 and value[:2] in ("19", "20", "25") else 0)
					if best is None or rank < best[0]:
						best = (rank, value)
		if best:
			return best[1]
	return None


# ---------------------------------------------------------------- List-Unsubscribe

def unsubscribe(message):
	"""('post', url), ('mail', address, subject), ('web', url) or None (RFC 2369 and RFC 8058)."""
	targets = re.findall(r"<\s*([^<>]+?)\s*>", re.sub(r"\r?\n\s*", "", message.listUnsubscribe))
	web = next((re.sub(r"\s+", "", t) for t in targets if t.lower().startswith("https://")), None)
	if web and "one-click" in message.listUnsubscribePost.lower():
		return ("post", web)
	mail = next((t for t in targets if t.lower().startswith("mailto:")), None)
	if mail:
		parts = urllib.parse.urlsplit(mail)
		address = urllib.parse.unquote(parts.path)
		subject = urllib.parse.parse_qs(parts.query).get("subject", ["unsubscribe"])[0]
		if re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+", address):
			return ("mail", address, " ".join(subject.split())[:500])
	return ("web", web) if web else None


def postUnsubscribe(url):
	"""One-click request. Blocking; raises MailError."""
	import urllib.error
	import urllib.request
	from .errors import MailError
	from .imap import networkError, sslContext

	class NoRedirect(urllib.request.HTTPRedirectHandler):
		def redirect_request(self, *args):
			return None  # RFC 8058 forbids redirects
	opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=sslContext()), NoRedirect)
	req = urllib.request.Request(url, data=b"List-Unsubscribe=One-Click", headers={"User-Agent": "MailAssist"})
	try:
		with opener.open(req, timeout=30) as resp:
			resp.read(1000)
	except urllib.error.HTTPError as e:
		raise MailError("rejected", "HTTP %d" % e.code)
	except urllib.error.URLError as e:
		raise networkError(e.reason if isinstance(e.reason, Exception) else e)
	except OSError as e:
		raise networkError(e)
