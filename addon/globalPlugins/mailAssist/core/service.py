# MailAssist - accounts at work
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

"""Each account has one worker thread that owns its IMAP connection. The user interface only
queues jobs and reads the cache, so NVDA never waits for the network."""

import itertools
import os
import queue
import shutil
import threading
import time
import uuid

from . import graph, imap, mime, smtp, storage
from .cache import DAY, Cache
from .errors import MailError

PAGE = 100
MAX_WINDOW = 2000
PREFETCH_SIZE = 2 * 1024 * 1024
USER, BACKGROUND = 0, 10
NEEDS_USER = ("auth", "need_login", "imap_disabled", "admin_consent", "bad_client", "no_mailbox")


class Worker:
	def __init__(self, service, account):
		self.service = service
		self.id = account["id"]
		self.cache = Cache(os.path.join(service.dir, "cache", self.id), service.days)
		self.error = None  # last connection problem, None while things work
		self.lastSync = 0
		self._conn = None
		self._queue = queue.PriorityQueue()
		self._count = itertools.count()
		self._stop = False
		self._syncing = False
		self._thread = threading.Thread(target=self._run, name="MailAssist-" + self.id, daemon=True)
		self._thread.start()

	@property
	def account(self):
		return self.service.store.get(self.id) or {}

	def submit(self, fn, done=None, priority=USER, retry=True):
		"""fn(connection) runs in the worker; done(result, error) is delivered to the UI thread."""
		self._queue.put((priority, next(self._count), fn, done, retry))

	def stop(self):
		self._stop = True
		self._queue.put((-1, next(self._count), None, None, False))
		conn = self._conn
		if conn:
			conn.interrupt()

	def _run(self):
		while not self._stop:
			_p, _n, fn, done, retry = self._queue.get()
			if self._stop or fn is None:
				break
			result, error = None, None
			for attempt in (0, 1):
				try:
					fresh = self._conn is None
					if fresh:
						self._conn = self._connect()
					result, error = self._conn.call(fn), None
					self.error = None
					break
				except MailError as e:
					error = e
				except Exception as e:
					if not self._stop:
						self.service.log("job failed", e)
					error = MailError("unexpected", "%s: %s" % (type(e).__name__, e))
				if error.code == "network":
					self._drop()
					# An idle connection that the server closed is normal: try once more with a new one
					if not fresh and retry and not self._stop:
						continue
				if self._conn is None:
					self.error = error
				break
			if self._stop:
				break
			if done:
				self.service.deliver(done, result, error)
		self._drop()

	def _connect(self):
		account = self.account
		if not account:
			raise MailError("cancelled")
		if account["auth"] == "graph":
			return graph.Connection(account, self.service.token(account))
		try:
			return imap.Connection(account, self.service.store.credentials(account))
		except MailError as e:
			if e.code != "auth" or account["auth"] == "password":
				raise
			# The token may have been withdrawn before its time: ask for a new one once
			return imap.Connection(account, self.service.store.credentials(account, force=True))

	def _drop(self):
		if self._conn:
			self._conn.close()
		self._conn = None

	# ------------------------------------------------------------ folders

	def folder(self, role):
		return next((f["raw"] for f in self.cache.folders() if f["role"] == role), None)

	def loadFolders(self, done=None):
		def job(conn):
			folders = [f for f in conn.folders() if f["select"]]
			self.cache.setFolders(folders)
			return folders
		self.submit(job, done)

	def _folderOf(self, conn, role):
		if not self.cache.folders():
			self.cache.setFolders([f for f in conn.folders() if f["select"]])
		return self.folder(role)

	# ------------------------------------------------------------ messages

	def sync(self, raw, done=None, more=0, priority=USER):
		"""Bring the newest part of a folder up to date. done receives {'new': [...], 'total': n}."""
		def job(conn):
			state = self.cache.state(raw)
			conn.select(raw)
			first = not state.entries
			if state.validity != conn.uidValidity:
				self.cache.reset(raw, conn.uidValidity)
				first = True
			want = min(MAX_WINDOW, max(PAGE, len(state.entries)) + more)
			if self.service.days and raw.upper() == "INBOX" and conn.exists:
				start = conn.firstSince(time.time() - self.service.days * DAY)
				if start:
					want = min(MAX_WINDOW, max(want, conn.exists - start + 1))
			flags = conn.window(want)
			fresh = conn.entries([u for u in flags if u not in state.entries])
			for uid in [u for u in state.entries if u not in flags]:
				state.entries.pop(uid, None)
				self.cache.dropBody(raw, state.validity, uid)
			for uid, value in flags.items():
				if uid in state.entries:
					state.entries[uid]["flags"] = value
			for entry in fresh:
				state.entries[entry["uid"]] = entry
			state.total = conn.exists
			state.synced = time.time()
			self.cache.save(raw)
			return {"new": [] if first else fresh, "total": conn.exists, "raw": raw}

		def finished(result, error):
			if raw.upper() == "INBOX":
				self._syncing = False
				if not error:
					self.lastSync = time.time()
					self.prefetch(raw)
				if priority == BACKGROUND:
					self.service.onBackground(self.id, result, error)
			if done:
				done(result, error)
		if raw.upper() == "INBOX":
			self._syncing = True
		self.submit(job, finished, priority)

	def background(self):
		if self.error and self.error.code in NEEDS_USER:
			return  # repeating a refused sign-in can lock the account: wait for the user
		if not self._syncing:
			if not self.cache.folders():
				self.loadFolders()
			self.sync("INBOX", priority=BACKGROUND)

	def prefetch(self, raw):
		"""Download bodies one per job, so that the user's own commands always go first."""
		uids = self.cache.wanted(raw, PREFETCH_SIZE)
		validity = self.cache.state(raw).validity

		def one(uid):
			def job(conn):
				if uid not in self.cache.state(raw).entries or self.cache.hasBody(raw, validity, uid):
					return
				conn.ensure(raw, validity)
				try:
					data = conn.raw(uid, PREFETCH_SIZE)
				except MailError as e:
					if e.code == "too_large":  # Graph tells the size only now: do not try again
						self.cache.state(raw).entries[uid]["size"] = PREFETCH_SIZE + 1
						return
					raise
				self.cache.putBody(raw, validity, uid, data)
			return job

		def step(_result, error):
			if uids and not (error and self.error):
				self.submit(one(uids.pop(0)), step, BACKGROUND)
			else:
				self.cache.purge(raw)
		if uids:
			self.submit(one(uids.pop(0)), step, BACKGROUND)

	def message(self, raw, uid, done):
		"""done(Message, error). Cached mail opens without a connection."""
		validity = self.cache.state(raw).validity

		def parse(data):
			return mime.Message(data)

		def local():
			data = self.cache.body(raw, validity, uid)
			if data is not None:
				try:
					message, error = parse(data), None
				except Exception as e:
					self.service.log("parse failed", e)
					message, error = None, MailError("unexpected", str(e))
				self.service.deliver(done, message, error)
				return

			def job(conn):
				conn.ensure(raw, validity)
				fetched = conn.raw(uid)
				self.cache.putBody(raw, validity, uid, fetched)
				return parse(fetched)
			self.submit(job, done)
		threading.Thread(target=local, name="MailAssistRead", daemon=True).start()

	def labels(self, raw, uid, done):
		def job(conn):
			conn.ensure(raw, self.cache.state(raw).validity)
			return conn.labels(uid, self.cache.folders())
		self.submit(job, done)

	def setLabels(self, raw, uids, add, remove, done):
		def job(conn):
			conn.ensure(raw, self.cache.state(raw).validity)
			conn.setLabels(uids, add, remove)
		self.submit(job, done)

	def _forget(self, raw, uids):
		state = self.cache.state(raw)
		for uid in uids:
			if state.entries.pop(uid, None):
				self.cache.dropBody(raw, state.validity, uid)
		self.cache.save(raw)

	def setFlag(self, raw, uids, flag, on, done=None):
		validity = self.cache.state(raw).validity

		def job(conn):
			conn.ensure(raw, validity)
			conn.setFlag(uids, flag, on)
			state = self.cache.state(raw)
			for uid in uids:
				entry = state.entries.get(uid)
				if entry:
					entry["flags"] = [f for f in entry["flags"] if f != flag] + ([flag] if on else [])
			self.cache.save(raw)
		self.submit(job, done)

	def move(self, raw, uids, target, done=None, role=None):
		"""target: folder name, or None with role 'trash', 'archive', 'junk' or 'inbox'."""
		validity = self.cache.state(raw).validity

		def job(conn):
			dest = target
			if dest is None:
				dest = self._folderOf(conn, role)
				if role == "archive" and conn.gmail:
					dest = self._folderOf(conn, "all")
			if not dest:
				raise MailError("no_folder", role or "")
			if dest == raw:
				raise MailError("same_folder")
			conn.ensure(raw, validity)
			mids = [self.cache.state(raw).entries.get(u, {}).get("mid") for u in uids]
			new = conn.move(uids, dest)
			self._forget(raw, uids)
			return {"account": self.id, "from": raw, "to": dest, "uids": new, "mids": mids}
		self.submit(job, done)

	def moveBack(self, moved, done=None):
		"""Undo move(). moved: its result."""
		def job(conn):
			uids = moved["uids"]
			if not uids:  # the server did not tell the new uids: look for the messages
				uids = set()
				for mid in moved["mids"]:
					if mid:
						uids |= set(conn.byMessageId(moved["to"], mid))
				uids = sorted(uids)
			if not uids:
				raise MailError("gone")
			conn.ensure(moved["to"])
			conn.move(uids, moved["from"])
			self._forget(moved["to"], uids)

		def finished(result, error):
			if error:
				if done:
					done(result, error)
			else:
				self.sync(moved["from"], lambda _r, e: done and done(_r, None))
		self.submit(job, finished)

	def search(self, raw, query, done):
		"""done({'raw', 'entries', 'local', 'count'}, error)"""
		def job(conn):
			place = raw
			if query.get("everywhere"):
				place = self._folderOf(conn, "all") or raw
			conn.select(place)
			state = self.cache.state(place)
			if state.validity != conn.uidValidity:
				self.cache.reset(place, conn.uidValidity)
			try:
				uids = conn.search(query)
			except MailError as e:
				if e.code != "search_charset":
					raise
				return self.localSearch(place, query)
			top = (uids if isinstance(uids, list) else sorted(uids, reverse=True))[:200]
			known = {u: state.entries[u] for u in top if u in state.entries}
			entries = list(known.values()) + conn.entries([u for u in top if u not in known])
			entries.sort(key=lambda e: e["date"], reverse=True)
			return {"raw": place, "entries": entries, "local": False, "count": len(uids)}

		def finished(result, error):
			if error and error.code == "network":
				result, error = self.localSearch(raw, query), None
			done(result, error)
		self.submit(job, finished)

	def localSearch(self, raw, query):
		"""Offline: headers always, message text where it has been downloaded."""
		state = self.cache.state(raw)
		found = []
		for e in state.sorted():
			if query.get("since") and e["date"] < query["since"]:
				continue
			if query.get("before") and e["date"] >= query["before"]:
				continue
			if query.get("unread") and "\\Seen" in e["flags"]:
				continue
			if query.get("flagged") and "\\Flagged" not in e["flags"]:
				continue
			if query.get("attachment") and not e["att"]:
				continue
			sender = " ".join(e["from"]).lower()
			if query.get("from") and query["from"].lower() not in sender:
				continue
			if query.get("subject") and query["subject"].lower() not in e["subject"].lower():
				continue
			text = (query.get("text") or query.get("gmail") or "").lower()
			if text and text not in e["subject"].lower() and text not in sender:
				data = self.cache.body(raw, state.validity, e["uid"])
				try:
					if data is None or text not in mime.Message(data).text.lower():
						continue
				except Exception:
					continue
			found.append(e)
		return {"raw": raw, "entries": found[:200], "local": True, "count": len(found)}


class Outbox:
	"""Messages wait here for the undo delay and while the computer is offline."""

	def __init__(self, service):
		self.service = service
		self.dir = os.path.join(service.dir, "outbox")
		self._lock = threading.RLock()
		self._wake = threading.Event()
		self._stop = False
		self.items = []
		try:
			names = sorted(os.listdir(self.dir))
		except OSError:
			names = []
		for name in names:
			if name.endswith(".item"):
				item = storage.readJson(os.path.join(self.dir, name), None)
				if item:
					if item["state"] == "sending":  # NVDA closed in the middle: never send twice
						item["state"], item["error"] = "unsure", ""
					self.items.append(item)
		self._thread = threading.Thread(target=self._run, name="MailAssistOutbox", daemon=True)
		self._thread.start()

	def _file(self, item, ext):
		return os.path.join(self.dir, item["id"] + ext)

	def _save(self, item):
		storage.writeJson(self._file(item, ".item"), item)

	def add(self, accountId, msg, recipients, delay, info):
		"""info: subject, draft id and the original message to mark as answered."""
		item = dict(info, id=uuid.uuid4().hex, account=accountId, recipients=recipients, state="waiting",
			due=time.time() + delay, error="", tries=0)
		del msg["Bcc"]
		storage.writeBytes(self._file(item, ".eml"), msg.as_bytes())
		with self._lock:
			self._save(item)
			self.items.append(item)
		self._wake.set()
		return item

	def list(self):
		with self._lock:
			return [dict(i) for i in self.items]

	def cancel(self, itemId=None):
		"""Take a message back. Without an id: the newest one still waiting. Returns the item or None."""
		with self._lock:
			for item in reversed(self.items):
				if item["state"] != "sending" and (item["id"] == itemId or (itemId is None and item["state"] == "waiting")):
					self._remove(item)
					return item
		return None

	def retry(self, itemId):
		with self._lock:
			for item in self.items:
				if item["id"] == itemId and item["state"] in ("failed", "unsure", "waiting"):
					item.update(state="waiting", due=time.time(), tries=0, error="")
					self._save(item)
		self._wake.set()

	def _remove(self, item):
		self.items = [i for i in self.items if i["id"] != item["id"]]
		for ext in (".item", ".eml"):
			try:
				os.remove(self._file(item, ext))
			except OSError:
				pass

	def stop(self):
		self._stop = True
		self._wake.set()

	def _next(self):
		with self._lock:
			waiting = [i for i in self.items if i["state"] == "waiting"]
			if not waiting:
				return None, 3600
			item = min(waiting, key=lambda i: i["due"])
			wait = item["due"] - time.time()
			if wait > 0:
				return None, wait
			item["state"] = "sending"
			self._save(item)
			return item, 0

	def _run(self):
		while not self._stop:
			try:
				item, wait = self._next()
				if item:
					self._send(item)
				else:
					self._wake.wait(min(wait, 3600))
					self._wake.clear()
			except Exception as e:
				self.service.log("outbox failed", e)
				self._wake.wait(30)
				self._wake.clear()

	def _send(self, item):
		account = self.service.store.get(item["account"])
		refused, error = {}, None
		try:
			if not account:
				raise MailError("rejected", "account removed")
			data = storage.readBytes(self._file(item, ".eml"))
			if account["auth"] == "graph":
				refused = graph.send(self.service.token(account), item["recipients"], data)
			else:
				refused = smtp.send(account, self.service.store.credentials(account), item["recipients"], data)
		except MailError as e:
			error = e
		except Exception as e:
			self.service.log("send failed", e)
			error = MailError("unsure" if not isinstance(e, (OSError, ValueError)) else "unexpected", str(e))
		with self._lock:
			if error:
				if error.code == "network":
					item["tries"] += 1
					item.update(state="waiting", due=time.time() + min(900, 30 * 2 ** min(item["tries"], 5)))
				else:
					item["state"] = "unsure" if error.code == "unsure" else "failed"
				item["error"] = error.code
				item["detail"] = error.detail
				self._save(item)
			else:
				self._remove(item)
				self.service.drafts.delete(item.get("draft"))
		if not error:
			if item.get("people"):
				self.service.prefs.remember(item["people"])
			self._after(item, account, data)
		self.service.deliver(self.service.onSent, dict(item, refused=refused), error)

	def _after(self, item, account, data):
		worker = self.service.workers.get(item["account"])
		if not worker:
			return
		from .providers import PROVIDERS
		if not PROVIDERS.get(account["provider"], {}).get("savesSent"):
			def job(conn):
				sent = worker._folderOf(conn, "sent")
				if sent:
					conn.append(sent, "(\\Seen)", data)
			worker.submit(job, None, BACKGROUND, retry=False)
		origin = item.get("origin")
		if origin:
			worker2 = self.service.workers.get(origin["account"])
			state = worker2 and worker2.cache.state(origin["raw"])
			if state and state.validity == origin["validity"]:
				worker2.setFlag(origin["raw"], [origin["uid"]], origin["flag"], True)


class Drafts:
	def __init__(self, folder):
		self.dir = os.path.join(folder, "drafts")

	def save(self, draftId, data):
		draftId = draftId or uuid.uuid4().hex
		storage.writeJson(os.path.join(self.dir, draftId + ".draft"), dict(data, id=draftId, saved=time.time()))
		return draftId

	def putBlob(self, draftId, data):
		name = "%s-%s.att" % (draftId, uuid.uuid4().hex[:8])
		storage.writeBytes(os.path.join(self.dir, name), data)
		return name

	def blob(self, name):
		return storage.readBytes(os.path.join(self.dir, os.path.basename(name)))

	def get(self, draftId):
		return storage.readJson(os.path.join(self.dir, draftId + ".draft"), None)

	def list(self, hidden=()):
		"""hidden: drafts that are waiting in the outbox."""
		try:
			names = os.listdir(self.dir)
		except OSError:
			return []
		found = [self.get(n[:-6]) for n in names if n.endswith(".draft") and n[:-6] not in hidden]
		return sorted((d for d in found if d and "body" in d), key=lambda d: d["saved"], reverse=True)

	def delete(self, draftId):
		if not draftId:
			return
		try:
			names = os.listdir(self.dir)
		except OSError:
			return
		for name in names:
			if name == draftId + ".draft" or name.startswith(draftId + "-"):
				try:
					os.remove(os.path.join(self.dir, name))
				except OSError:
					pass


class Preferences:
	"""Templates and important people: personal, so encrypted like the mail and not in NVDA's configuration."""

	def __init__(self, folder):
		self._path = os.path.join(folder, "prefs.dat")
		self._lock = threading.RLock()
		data = storage.readJson(self._path, {})
		self.templates = data.get("templates", [])
		self.vip = data.get("vip", [])
		self.written = data.get("written", {})  # {address: name} of people the user has sent mail to

	def _save(self):
		storage.writeJson(self._path, {"templates": self.templates, "vip": self.vip, "written": self.written})

	def remember(self, people):
		with self._lock:
			for name, address in people:
				self.written[address.lower()] = name or self.written.get(address.lower(), "")
			self._save()

	def merge(self, templates, vip):
		with self._lock:
			names = {t["name"] for t in templates}
			self.templates = sorted([t for t in self.templates if t["name"] not in names] + templates, key=lambda t: t["name"].lower())
			self.vip = list(dict.fromkeys(self.vip + vip))
			self._save()

	def isVip(self, address):
		return address.lower() in self.vip

	def toggleVip(self, address):
		with self._lock:
			low = address.lower()
			self.vip = [a for a in self.vip if a != low] if low in self.vip else self.vip + [low]
			self._save()
			return low in self.vip

	def putTemplate(self, name, subject, body):
		with self._lock:
			self.templates = sorted([t for t in self.templates if t["name"] != name]
				+ [{"name": name, "subject": subject, "body": body}], key=lambda t: t["name"].lower())
			self._save()

	def deleteTemplate(self, name):
		with self._lock:
			self.templates = [t for t in self.templates if t["name"] != name]
			self._save()


class Service:
	def __init__(self, folder, store, days, deliver, onSent, log=lambda text, e=None: None, minutes=5,
			onBackground=lambda accountId, result, error: None):
		"""deliver(fn, *args) runs fn in the UI thread."""
		self.dir = folder
		self.store = store
		self.days = days
		self.deliver = deliver
		self.onSent = onSent
		self.onBackground = onBackground  # an automatic check finished; result["new"] holds new messages
		self.log = log
		self.minutes = minutes
		self.workers = {}
		self.drafts = Drafts(folder)
		self.prefs = Preferences(folder)
		self._stop = threading.Event()
		for account in store.all():
			self.start(account)
		self.outbox = Outbox(self)
		threading.Thread(target=self._timer, name="MailAssistTimer", daemon=True).start()

	def token(self, account):
		return lambda force=False: self.store.credentials(account, force)[1]

	def start(self, account, clear=False):
		"""clear: the account changed its connection type, so cached folder names and ids are useless."""
		old = self.workers.get(account["id"])
		self.stopAccount(account["id"])
		if clear and old:
			old._thread.join(2)
			old.cache.clear()
		self.workers[account["id"]] = Worker(self, account)
		self.workers[account["id"]].background()

	def stopAccount(self, accountId):
		worker = self.workers.pop(accountId, None)
		if worker:
			worker.stop()

	def removeAccount(self, accountId):
		worker = self.workers.get(accountId)
		self.stopAccount(accountId)
		self.store.remove(accountId)
		if worker:
			worker._thread.join(2)
			worker.cache.clear()

	def setDays(self, days):
		if days == self.days:
			return
		self.days = days
		for account in self.store.all():
			worker = self.workers.get(account["id"])
			self.stopAccount(account["id"])
			if not days and worker:
				worker._thread.join(2)
				shutil.rmtree(worker.cache.dir, ignore_errors=True)
			self.start(account)

	def _timer(self):
		last = time.monotonic()
		while not self._stop.wait(10):
			if time.monotonic() - last < self.minutes * 60:
				continue
			last = time.monotonic()
			for worker in list(self.workers.values()):
				worker.background()

	def inbox(self, accountId=None):
		"""[(account id, entry)] newest first, from the cache."""
		result = []
		for wid, worker in list(self.workers.items()):
			if accountId in (None, wid):
				for e in worker.cache.state("INBOX").sorted():
					e["acc"] = wid
					result.append((wid, e))
		return sorted(result, key=lambda x: x[1]["date"], reverse=True)

	def contacts(self):
		"""{address: name} of people seen in cached mail, most frequent first."""
		count, names = {}, {}
		own = {a["email"].lower() for a in self.store.all()}
		for addr, name in list(self.prefs.written.items()):
			if addr not in own:
				count[addr] = 5
				if name:
					names[addr] = name
		for worker in list(self.workers.values()):
			for raw in ("INBOX", worker.folder("sent")):
				if not raw:
					continue
				for e in worker.cache.state(raw).sorted():
					for name, addr in ([e["from"]] if raw == "INBOX" else e["to"]):
						low = addr.lower()
						if "@" not in low or low in own or low.startswith(("no-reply", "noreply", "no_reply", "donotreply")):
							continue
						count[low] = count.get(low, 0) + (1 if raw == "INBOX" else 5)
						if name and low not in names:
							names[low] = name
		return [(names.get(a, ""), a) for a in sorted(count, key=lambda a: (-count[a], a))]

	def known(self):
		"""The user and the people the user has written to, for spotting impostors."""
		found = [(a["name"], a["email"]) for a in self.store.all()] + [(n, a) for a, n in list(self.prefs.written.items())]
		for worker in list(self.workers.values()):
			sent = worker.folder("sent")
			if sent:
				found += [tuple(p) for e in worker.cache.state(sent).sorted() for p in e["to"]]
		return found

	def terminate(self):
		self._stop.set()
		self.outbox.stop()
		for wid in list(self.workers):
			self.stopAccount(wid)


def _findSignIn(account, credentials):
	"""Connect, trying the other forms that company mail servers want. Only for a test the user asked
	for: in the background, repeated refusals would slow down or lock the account."""
	try:
		return imap.Connection(account, credentials)
	except MailError as e:
		if e.code != "auth" or account["provider"] != "other" or credentials[0] != "password":
			raise
		first = e
	others = []
	if "AUTHENTICATIONFAILED" not in first.detail.upper():  # the server disliked the method, not the password
		others.append({"login": "LOGIN"})
	if account["username"].lower() == account["email"].lower():
		others.append({"username": account["username"].partition("@")[0]})
	for change in others:
		try:
			conn = imap.Connection(dict(account, **change), credentials)
		except MailError:
			continue
		account.update(change)
		return conn
	raise first  # the first answer is the useful one


def testAccount(account, credentials):
	"""Blocking. Raises MailError with .part 'imap' or 'smtp'. May correct the account's user name or method."""
	if account["auth"] == "graph":
		graph.Connection(account, credentials)
		return
	account.pop("login", None)
	for part, connect in (("imap", _findSignIn), ("smtp", smtp.connect)):
		try:
			conn = connect(account, credentials)
			conn.close()
		except MailError as e:
			e.part = part
			raise
