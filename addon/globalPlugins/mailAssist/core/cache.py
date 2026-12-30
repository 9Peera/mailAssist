# MailAssist - offline mail
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import hashlib
import os
import shutil
import threading
import time

from . import storage

DAY = 86400


def _key(text):
	return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _bodyName(validity, uid):
	return "%d-%s.eml" % (validity, uid if isinstance(uid, int) else _key(uid))


class FolderState:
	"""What is known about one folder. entries: {uid: entry}"""

	def __init__(self, raw, data=None):
		data = data or {}
		self.raw = raw
		self.validity = data.get("validity", 0)
		self.total = data.get("total", 0)
		self.synced = data.get("synced", 0)
		self.entries = {e["uid"]: e for e in data.get("entries", [])}

	def dump(self):
		return {"validity": self.validity, "total": self.total, "synced": self.synced, "entries": list(self.entries.values())}

	def sorted(self):
		return sorted((e for e in list(self.entries.values()) if "\\Deleted" not in e["flags"]),
			key=lambda e: (e["date"], str(e["uid"]).zfill(12)), reverse=True)


class Cache:
	"""One account. With days = 0 nothing is written to disk and only headers stay in memory."""

	def __init__(self, folder, days):
		self.dir = folder
		self.days = days
		self._lock = threading.RLock()
		self._states = {}
		self._folders = storage.readJson(os.path.join(folder, "folders.dat"), []) if days else []

	def _stateFile(self, raw):
		return os.path.join(self.dir, _key(raw) + ".idx")

	def _bodyFile(self, raw, validity, uid):
		return os.path.join(self.dir, _key(raw), _bodyName(validity, uid))

	def folders(self):
		with self._lock:
			return list(self._folders)

	def setFolders(self, folders):
		with self._lock:
			changed = folders != self._folders
			self._folders = folders
		if changed and self.days:
			storage.writeJson(os.path.join(self.dir, "folders.dat"), folders)

	def state(self, raw):
		with self._lock:
			if raw not in self._states:
				self._states[raw] = FolderState(raw, storage.readJson(self._stateFile(raw), {}) if self.days else None)
			return self._states[raw]

	def save(self, raw):
		if self.days:
			with self._lock:
				data = self.state(raw).dump()
			storage.writeJson(self._stateFile(raw), data)

	def reset(self, raw, validity):
		with self._lock:
			state = self.state(raw)
			state.entries.clear()
			state.validity = validity
		shutil.rmtree(os.path.join(self.dir, _key(raw)), ignore_errors=True)

	def body(self, raw, validity, uid):
		if not self.days:
			return None
		try:
			return storage.readBytes(self._bodyFile(raw, validity, uid))
		except (OSError, ValueError):
			return None

	def hasBody(self, raw, validity, uid):
		return bool(self.days) and os.path.isfile(self._bodyFile(raw, validity, uid))

	def putBody(self, raw, validity, uid, data):
		if self.days:
			storage.writeBytes(self._bodyFile(raw, validity, uid), data)

	def dropBody(self, raw, validity, uid):
		try:
			os.remove(self._bodyFile(raw, validity, uid))
		except OSError:
			pass

	def wanted(self, raw, maxSize):
		"""uids to download for offline reading, newest first."""
		if not self.days:
			return []
		limit = time.time() - self.days * DAY
		state = self.state(raw)
		return [e["uid"] for e in state.sorted()
			if e["date"] >= limit and e["size"] <= maxSize and not self.hasBody(raw, state.validity, e["uid"])]

	def purge(self, raw):
		"""Delete bodies that are too old or whose message is gone."""
		folder = os.path.join(self.dir, _key(raw))
		state = self.state(raw)
		limit = time.time() - self.days * DAY
		keep = {_bodyName(state.validity, uid) for uid, e in list(state.entries.items()) if e["date"] >= limit}
		# Older messages the user opened stay for one day
		try:
			names = os.listdir(folder)
		except OSError:
			return
		for name in names:
			path = os.path.join(folder, name)
			try:
				if name not in keep and time.time() - os.path.getmtime(path) > DAY:
					os.remove(path)
			except OSError:
				pass

	def clear(self):
		with self._lock:
			self._states = {}
			self._folders = []
		shutil.rmtree(self.dir, ignore_errors=True)
