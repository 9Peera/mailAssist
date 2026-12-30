# MailAssist - account storage
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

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


class AccountStore:
	def __init__(self, folder):
		self._path = os.path.join(folder, "accounts.dat")
		self._lock = threading.RLock()
		self._refreshLock = threading.Lock()
		data = storage.readJson(self._path, {})
		self._accounts = data.get("accounts", [])
		self._clients = data.get("clients", {})

	def _save(self):
		storage.writeJson(self._path, {"accounts": self._accounts, "clients": self._clients})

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
			return dict(self._clients.get("microsoft" if service == "graph" else service, {}))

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
			return "password", account.get("password", "")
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
