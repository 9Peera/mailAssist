# MailAssist - settings kept by the mail provider: automatic replies and rules
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

"""These work even when the computer is off. All functions block; run them in a thread."""

import calendar
import html
import time
import urllib.parse

from . import graph, mime
from .errors import MailError

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


def available(account):
	return account.get("auth") in ("graph", "google")


def open_(account, getToken):
	if account["auth"] == "graph":
		return Microsoft(getToken)
	if account["auth"] == "google":
		return Google(getToken)
	raise MailError("unsupported")


def _explain(fn):
	"""Turn 'forbidden' into what the user has to do."""
	def run(*args):
		try:
			return fn(*args)
		except MailError as e:
			low = e.detail.lower()
			if e.code == "rejected" and ("has not been used" in low or "is disabled" in low):
				raise MailError("api_off", e.detail)
			if e.code == "rejected" and ("insufficient" in low or "accessdenied" in low or "access is denied" in low):
				raise MailError("more_consent", e.detail)
			raise
	return run


class Google:
	def __init__(self, getToken):
		self.c = graph.Client(getToken, GMAIL)

	@_explain
	def getReply(self):
		v = self.c.json("GET", "/settings/vacation")
		text = v.get("responseBodyPlainText") or (mime.htmlToText(v["responseBodyHtml"])[0] if v.get("responseBodyHtml") else "")
		return {"on": bool(v.get("enableAutoReply")), "subject": v.get("responseSubject", ""), "text": text,
			"contacts": bool(v.get("restrictToContacts")), "start": int(v.get("startTime") or 0) // 1000, "end": int(v.get("endTime") or 0) // 1000}

	@_explain
	def setReply(self, r):
		body = {"enableAutoReply": r["on"], "responseSubject": r["subject"], "responseBodyPlainText": r["text"], "restrictToContacts": r["contacts"]}
		if r["start"]:
			body["startTime"] = str(int(r["start"]) * 1000)
		if r["end"]:
			body["endTime"] = str(int(r["end"]) * 1000)
		self.c.json("PUT", "/settings/vacation", body)

	def _labels(self):
		return {x["id"]: x["name"] for x in self.c.json("GET", "/labels").get("labels", [])}

	@_explain
	def rules(self):
		found = self.c.json("GET", "/settings/filters").get("filter", [])
		names = self._labels() if found else {}
		out = []
		for f in found:
			crit, act = f.get("criteria", {}), f.get("action", {})
			add, remove = act.get("addLabelIds", []), act.get("removeLabelIds", [])
			out.append({"id": f["id"], "when": {k: str(v) for k, v in crit.items() if v}, "folder": next((names.get(i, i) for i in add), ""),
				"read": "UNREAD" in remove, "archive": "INBOX" in remove})
		return out

	@_explain
	def addRule(self, sender, folder, read):
		"""folder: {'raw', 'name'} or None"""
		action = {"addLabelIds": [], "removeLabelIds": ["UNREAD"] if read else []}
		if folder:
			ids = {n: i for i, n in self._labels().items()}
			if folder["name"] not in ids:
				raise MailError("no_folder", folder["name"])
			action["addLabelIds"].append(ids[folder["name"]])
			action["removeLabelIds"].append("INBOX")
		self.c.json("POST", "/settings/filters", {"criteria": {"from": sender}, "action": action})

	@_explain
	def deleteRule(self, ruleId):
		self.c.request("DELETE", "/settings/filters/" + urllib.parse.quote(ruleId, safe=""))


class Microsoft:
	def __init__(self, getToken):
		self.c = graph.Client(getToken)

	@_explain
	def getReply(self):
		v = self.c.json("GET", "/me/mailboxSettings").get("automaticRepliesSetting", {})
		text = mime.htmlToText(v.get("externalReplyMessage") or v.get("internalReplyMessage") or "")[0]
		on, scheduled = v.get("status") in ("alwaysEnabled", "scheduled"), v.get("status") == "scheduled"

		def stamp(name):
			# Graph answers in UTC unless asked otherwise
			return graph._time((v.get(name) or {}).get("dateTime")) if scheduled else 0
		return {"on": on, "subject": None, "text": text, "contacts": v.get("externalAudience") == "contactsOnly",
			"start": stamp("scheduledStartDateTime"), "end": stamp("scheduledEndDateTime")}

	@_explain
	def setReply(self, r):
		text = html.escape(r["text"]).replace("\n", "<br>")
		scheduled = bool(r["start"] and r["end"])
		v = {"status": ("scheduled" if scheduled else "alwaysEnabled") if r["on"] else "disabled",
			"externalAudience": "contactsOnly" if r["contacts"] else "all", "internalReplyMessage": text, "externalReplyMessage": text}
		if scheduled:
			for name, key in (("scheduledStartDateTime", "start"), ("scheduledEndDateTime", "end")):
				v[name] = {"dateTime": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(r[key])), "timeZone": "UTC"}
		self.c.json("PATCH", "/me/mailboxSettings", {"automaticRepliesSetting": v})

	@_explain
	def rules(self):
		out = []
		for r in self.c.json("GET", "/me/mailFolders/inbox/messageRules").get("value", []):
			act = r.get("actions") or {}
			when = {"name": r.get("displayName", "")}
			people = [(p.get("emailAddress") or {}).get("address", "") for p in (r.get("conditions") or {}).get("fromAddresses") or []]
			if people:
				when["from"] = ", ".join(people)
			out.append({"id": r["id"], "when": when, "folder": act.get("moveToFolder") or "", "read": bool(act.get("markAsRead")), "archive": False})
		return out

	@_explain
	def addRule(self, sender, folder, read):
		action = {"stopProcessingRules": True}
		if folder:
			action["moveToFolder"] = folder["raw"]
		if read:
			action["markAsRead"] = True
		self.c.json("POST", "/me/mailFolders/inbox/messageRules", {"displayName": "MailAssist: " + sender, "sequence": 1, "isEnabled": True,
			"conditions": {"fromAddresses": [{"emailAddress": {"address": sender}}]}, "actions": action})

	@_explain
	def deleteRule(self, ruleId):
		self.c.request("DELETE", "/me/mailFolders/inbox/messageRules/" + urllib.parse.quote(ruleId, safe=""))


def dayStart(year, month, day):
	"""Local midnight."""
	return int(time.mktime((year, month, day, 0, 0, 0, 0, 0, -1)))


def dayEnd(year, month, day):
	last = calendar.monthrange(year, month)[1]
	assert 1 <= day <= last
	return int(time.mktime((year, month, day + 1, 0, 0, 0, 0, 0, -1))) - 60
