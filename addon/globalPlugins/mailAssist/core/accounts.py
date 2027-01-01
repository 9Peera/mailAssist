# MailAssist - account storage
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import json
import os
import threading
import time
import uuid

from . import oauth, providers, storage
from .errors import MailError


def newAccount(email, provider, servers=None, auth=None, name="", username=""):
	info = providers.PROVIDERS[provider]
	servers = servers or {}
	if provider == "microsoft" and providers.byDomain(email) == "microsoft":
		servers = dict({"smtp": ("smtp-mail.outlook.com", 587, "starttls")}, **servers)  # personal accounts
	return {
		"id": uuid.uuid4().hex[:12],
		"email": email.strip(),
		"name": name.strip(),
		"username": username.strip() or email.strip(),
		"provider": provider,
		"auth": auth or info["auths"][0],
		"imap": list(servers.get("imap") or info["imap"]),
		"smtp": list(servers.get("smtp") or info["smtp"]),
		"signature": "",
	}


def readDefaults(path):
	"""Client IDs that come with MailAssist, so that users need none of their own. Empty ones are ignored."""
	try:
		with open(path, encoding="utf-8") as f:
			data = json.load(f)
		return {s: data[s] for s in ("google", "microsoft") if oauth.validClient(s, data.get(s))}
	except (OSError, ValueError, TypeError, AttributeError):
		return {}


class AccountStore:
	def __init__(self, folder, defaults=None):
		self._defaults = defaults or {}
		self._path = os.path.join(folder, "accounts.dat")
		self._lock = threading.RLock()
		self._refreshLock = threading.Lock()
		data = storage.readJson(self._path, {})
		self._accounts = data.get("accounts", [])
		self._clients = data.get("clients", {})
		self._domains = data.get("domains", {})  # from an organisation's settings file

	def _save(self):
		storage.writeJson(self._path, {"accounts": self._accounts, "clients": self._clients, "domains": self._domains})

	def all(self):
		with self._lock:
			return [dict(a) for a in self._accounts]

	def get(self, accountId):
		with self._lock:
			return next((dict(a) for a in self._accounts if a["id"] == accountId), None)

	def byEmail(self, email):
		return next((a for a in self.all() if a["email"].lower() == email.strip().lower()), None)

	def put(self, account):
		with self._lock:
			for i, old in enumerate(self._accounts):
				if old["id"] == account["id"]:
					self._accounts[i] = dict(account)
					break
			else:
				self._accounts.append(dict(account))
			self._save()

	def remove(self, accountId):
		with self._lock:
			self._accounts = [a for a in self._accounts if a["id"] != accountId]
			self._save()

	def client(self, service):
		with self._lock:
			service = "microsoft" if service == "graph" else service
			return dict(self._clients.get(service) or self._defaults.get(service, {}))

	def ownClients(self):
		"""Without the ones that come with MailAssist."""
		with self._lock:
			return {s: dict(c) for s, c in self._clients.items() if oauth.validClient(s, c)}

	def domains(self):
		with self._lock:
			return dict(self._domains)

	def addDomains(self, domains):
		if domains:
			with self._lock:
				self._domains.update(domains)
				self._save()

	def setClient(self, service, client):
		if not oauth.validClient(service, client):
			raise MailError("bad_client")
		with self._lock:
			self._clients["microsoft" if service == "graph" else service] = dict(client)
			self._save()

	def credentials(self, account, force=False, stored=True):
		"""Returns ('password', secret) or ('token', access token), refreshing when needed.

		stored=False: use the sign-in in account itself, for settings that are not saved yet."""
		if account["auth"] == "password":
			if not account.get("password"):
				raise MailError("need_login")  # came from a settings file
			return "password", account["password"]
		# A separate lock: the network call must not block the user interface reading the account list
		with self._refreshLock:
			current = (stored and self.get(account["id"])) or account
			token = current.get("token")
			if not token:
				raise MailError("need_login")
			if force or token["expires"] < time.time():
				token = oauth.refresh(account["auth"], token)
				with self._lock:
					saved = stored and self.get(account["id"])
					if saved:
						saved["token"] = token
						self.put(saved)
				account["token"] = token
			return "token", token["access"]
