# MailAssist - mail providers and server discovery
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree

from .imap import sslContext

# auth: password = password or app password, google / microsoft = OAuth 2.0
# savesSent: the provider files sent mail by itself, so MailAssist must not add a second copy
PROVIDERS = {
	"gmail": {
		"name": "Gmail", "domains": ("gmail.com", "googlemail.com"),
		"imap": ("imap.gmail.com", 993, "ssl"), "smtp": ("smtp.gmail.com", 465, "ssl"),
		"auths": ("password", "google"), "appPassword": True, "savesSent": True,
		"passwordUrl": "https://myaccount.google.com/apppasswords",
	},
	"workspace": {
		"name": "Google Workspace", "domains": (),
		"imap": ("imap.gmail.com", 993, "ssl"), "smtp": ("smtp.gmail.com", 465, "ssl"),
		"auths": ("google",), "savesSent": True,
	},
	"microsoft": {
		"name": "Outlook.com / Microsoft 365",
		"domains": ("outlook.com", "hotmail.com", "live.com", "msn.com", "outlook.co.th", "hotmail.co.th",
			"windowslive.com", "passport.com"),
		"imap": ("outlook.office365.com", 993, "ssl"), "smtp": ("smtp.office365.com", 587, "starttls"),
		"auths": ("graph",), "savesSent": True,
	},
	"yahoo": {
		"name": "Yahoo Mail", "domains": ("yahoo.com", "yahoo.co.th", "ymail.com", "rocketmail.com", "myyahoo.com"),
		"imap": ("imap.mail.yahoo.com", 993, "ssl"), "smtp": ("smtp.mail.yahoo.com", 465, "ssl"),
		"auths": ("password",), "appPassword": True, "savesSent": True,
		"passwordUrl": "https://login.yahoo.com/account/security",
	},
	"icloud": {
		"name": "iCloud Mail", "domains": ("icloud.com", "me.com", "mac.com"),
		"imap": ("imap.mail.me.com", 993, "ssl"), "smtp": ("smtp.mail.me.com", 587, "starttls"),
		"auths": ("password",), "appPassword": True, "savesSent": False,
		"passwordUrl": "https://account.apple.com/account/manage",
	},
	"other": {
		"name": "IMAP / SMTP", "domains": (), "imap": ("", 993, "ssl"), "smtp": ("", 465, "ssl"),
		"auths": ("password",), "savesSent": False,
	},
}
ORDER = ("gmail", "workspace", "microsoft", "yahoo", "icloud", "other")

_DOMAIN = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def domainOf(email):
	return email.rpartition("@")[2].strip().lower()


def byDomain(email):
	domain = domainOf(email)
	for key, info in PROVIDERS.items():
		if domain in info["domains"]:
			return key
	return None


def _get(url, timeout=8):
	req = urllib.request.Request(url, headers={"User-Agent": "MailAssist"})
	with urllib.request.urlopen(req, timeout=timeout, context=sslContext()) as resp:
		if not resp.geturl().lower().startswith("https://"):
			raise ValueError("insecure redirect")
		return resp.read(200000)


def _fromMx(domain, get):
	data = json.loads(get("https://dns.google/resolve?" + urllib.parse.urlencode({"name": domain, "type": "MX"})))
	hosts = " ".join(str(a.get("data", "")).lower() for a in data.get("Answer", []))
	if "google.com" in hosts or "googlemail.com" in hosts:
		return "workspace"
	if "mail.protection.outlook.com" in hosts or "mx.microsoft" in hosts:
		return "microsoft"
	if "icloud.com" in hosts:
		return "icloud"
	return None


def parseAutoconfig(raw):
	"""Mozilla autoconfig XML -> {'imap': (host, port, security), 'smtp': ...}; encrypted servers only."""
	if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
		return None
	root = ElementTree.fromstring(raw)
	found = {}
	for tag, kind in (("incomingServer", "imap"), ("outgoingServer", "smtp")):
		for node in root.iter(tag):
			if node.get("type") != kind or kind in found:
				continue
			security = {"SSL": "ssl", "STARTTLS": "starttls"}.get((node.findtext("socketType") or "").strip().upper())
			host = (node.findtext("hostname") or "").strip().lower()
			port = (node.findtext("port") or "").strip()
			if security and _DOMAIN.match(host) and port.isdigit():
				found[kind] = (host, int(port), security)
	return found if len(found) == 2 else None


def discover(email, get=_get):
	"""Find provider and servers. Only the part after @ is sent out, never the whole address.

	Returns (providerKey, servers or None)."""
	key = byDomain(email)
	if key:
		return key, None
	domain = domainOf(email)
	if not _DOMAIN.match(domain):
		return "other", None
	try:
		key = _fromMx(domain, get)
		if key:
			return key, None
	except Exception:
		pass
	for url in (
		"https://autoconfig.%s/mail/config-v1.1.xml" % domain,
		"https://autoconfig.thunderbird.net/v1.1/%s" % domain,
	):
		try:
			servers = parseAutoconfig(get(url))
		except Exception:
			continue
		if servers:
			return "other", servers
	# A reasonable starting point the user can correct
	return "other", {"imap": ("mail." + domain, 993, "ssl"), "smtp": ("mail." + domain, 465, "ssl"), "guess": True}
