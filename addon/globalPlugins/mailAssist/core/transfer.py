# MailAssist - settings files
# Copyright (C) 2027 Peera Pilarit
# Released under GPL 2

"""One file format for two uses: moving one's own settings to another computer, and giving a whole
organisation everything it needs to sign in. Passwords and sign-ins are never written or read.

A file can come from anyone, so every value is checked, and the user sees a summary before it is used."""

import json
import re

from . import oauth, providers
from .errors import MailError

MAX_SIZE = 2 * 1024 * 1024
_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
_EMAIL = re.compile(r"^[^\s@<>,;:\"()\[\]\\]{1,64}@[^\s@<>,;:\"()\[\]\\]{3,250}$")


def _range(low, high):
	return lambda v: type(v) is int and low <= v <= high


def _option(*values):
	return lambda v: v in values


def _bool(v):
	return type(v) is bool


SETTINGS = {
	"speechLanguage": _option("auto", "th", "en"), "feedback": _option("both", "speech", "earcon"), "buddhistYear": _bool,
	"listOrder": _option("sender", "subject", "date"), "offlineDays": _range(0, 365), "sendDelay": _range(0, 120),
	"confirmSend": _bool, "confirmDelete": _bool, "newMail": _option("speech", "sound", "vip", "off"),
	"checkMinutes": _range(1, 60), "quiet": _bool, "quietFrom": _range(0, 23), "quietTo": _range(0, 23),
}


def _dump(content):
	return json.dumps(dict({"format": "MailAssist", "version": 1}, **content), ensure_ascii=False, indent=1)


def exportMine(store, prefs, settings):
	keep = ("email", "name", "username", "provider", "auth", "imap", "smtp", "signature", "login")
	return _dump({
		"accounts": [{k: a[k] for k in keep if k in a} for a in store.all()],
		"clients": store.ownClients(), "domains": store.domains(), "templates": prefs.templates, "vip": prefs.vip,
		"settings": {k: settings[k] for k in SETTINGS},
	})


def exportOrganisation(store):
	"""Sign-in details for the domains of the user's own accounts. No addresses or names."""
	domains = dict(store.domains())
	for a in store.all():
		domain = providers.domainOf(a["email"])
		if providers.byDomain(a["email"]):
			continue  # gmail.com and so on belong to everyone
		domains[domain] = {"provider": a["provider"]}
		if a["provider"] == "other":
			domains[domain].update(imap=a["imap"], smtp=a["smtp"])
	if not domains:
		raise MailError("no_domain")
	used = {"workspace": "google", "microsoft": "microsoft"}
	need = {used[d["provider"]] for d in domains.values() if d["provider"] in used}
	return _dump({"domains": domains, "clients": {s: c for s, c in store.ownClients().items() if s in need}})


# ---------------------------------------------------------------- reading

def _text(value, limit=500):
	return value[:limit] if isinstance(value, str) else ""


def _server(value):
	if not (isinstance(value, list) and len(value) == 3 and isinstance(value[0], str)):
		return None
	host = value[0].strip().lower()
	if _HOST.match(host) and type(value[1]) is int and 0 < value[1] < 65536 and value[2] in ("ssl", "starttls"):
		return [host, value[1], value[2]]
	return None


def _place(value):
	"""{'provider', and for 'other' the servers}. Known providers always get their own servers, so a file
	cannot send a Gmail password anywhere else."""
	if not isinstance(value, dict) or value.get("provider") not in providers.PROVIDERS:
		return None
	if value["provider"] != "other":
		return {"provider": value["provider"]}
	imap, smtp = _server(value.get("imap")), _server(value.get("smtp"))
	return {"provider": "other", "imap": imap, "smtp": smtp} if imap and smtp else None


def _list(value, limit):
	return value[:limit] if isinstance(value, list) else []


def _dict(value):
	return value if isinstance(value, dict) else {}


def parse(text):
	try:
		data = json.loads(text)
	except ValueError:
		raise MailError("bad_file")
	if not isinstance(data, dict) or data.get("format") != "MailAssist" or data.get("version") != 1:
		raise MailError("bad_file")
	out = {"accounts": [], "clients": {}, "domains": {}, "templates": [], "vip": [], "settings": {}}
	for service in ("google", "microsoft"):
		c = _dict(_dict(data.get("clients")).get(service))
		client = {k: _text(c.get(k), 200).strip() for k in ("client_id", "client_secret")}
		if oauth.validClient(service, client):
			out["clients"][service] = client
	for domain, value in list(_dict(data.get("domains")).items())[:200]:
		place = _place(value)
		domain = domain.strip().lower()
		if place and _HOST.match(domain) and not providers.byDomain("x@" + domain):
			out["domains"][domain] = place
	for a in _list(data.get("accounts"), 50):
		place = _place(a)
		if not place or not _EMAIL.match(_text(a.get("email"))):
			continue
		if place["provider"] == "other" and providers.byDomain(a["email"]):
			place = {"provider": providers.byDomain(a["email"])}  # never another server for gmail.com and so on
		auths = providers.PROVIDERS[place["provider"]]["auths"]
		out["accounts"].append(dict(place, email=a["email"], name=_text(a.get("name"), 200), signature=_text(a.get("signature"), 5000),
			username=_text(a.get("username"), 320), auth=a.get("auth") if a.get("auth") in auths else auths[0],
			login="LOGIN" if a.get("login") == "LOGIN" else ""))
	for t in _list(data.get("templates"), 500):
		if isinstance(t, dict) and _text(t.get("name")).strip():
			out["templates"].append({"name": _text(t["name"], 200).strip(), "subject": _text(t.get("subject")), "body": _text(t.get("body"), 100000)})
	out["vip"] = [v.lower() for v in _list(data.get("vip"), 2000) if isinstance(v, str) and _EMAIL.match(v)]
	out["settings"] = {k: v for k, v in _dict(data.get("settings")).items() if k in SETTINGS and SETTINGS[k](v)}
	if not any(out.values()):
		raise MailError("bad_file")
	return out


def read(path):
	try:
		with open(path, encoding="utf-8-sig") as f:
			text = f.read(MAX_SIZE + 1)
	except (OSError, UnicodeDecodeError):
		raise MailError("bad_file")
	if len(text) > MAX_SIZE:
		raise MailError("bad_file")
	return parse(text)


def apply(data, store, prefs):
	"""Returns the accounts that were added. Accounts that exist already are left alone."""
	from .accounts import newAccount
	for service, client in data["clients"].items():
		store.setClient(service, client)
	store.addDomains(data["domains"])
	added = []
	for a in data["accounts"]:
		if store.byEmail(a["email"]):
			continue
		servers = {k: a[k] for k in ("imap", "smtp")} if a["provider"] == "other" else None
		account = newAccount(a["email"], a["provider"], servers, a["auth"], a["name"], a["username"] if a["provider"] == "other" else "")
		account["signature"] = a["signature"]
		if a["login"]:
			account["login"] = a["login"]
		store.put(account)
		added.append(account)
	prefs.merge(data["templates"], data["vip"])
	return added
