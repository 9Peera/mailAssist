# MailAssist - e-mail for NVDA
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import os
import time

import api
import globalPluginHandler
import globalVars
import gui
import wx
from logHandler import log
from scriptHandler import script

from .lang import L, conf, describe, errorText, registerConfig, senderName

registerConfig()

from . import feedback  # noqa: E402
from .core import mime, safety, storage  # noqa: E402
from .core.accounts import AccountStore, readDefaults  # noqa: E402
from .core.service import Service  # noqa: E402

LAYER = {
	"kb:i": "layerInbox", "kb:u": "layerUnread", "kb:n": "layerNew", "kb:f": "layerSearch", "kb:a": "layerAccount",
	"kb:shift+a": "layerAccounts", "kb:s": "layerSync", "kb:d": "layerDrafts", "kb:o": "layerOutbox", "kb:z": "layerUndoSend", "kb:c": "layerCode",
	"kb:h": "layerHelp", "kb:escape": "layerCancel",
}
LAYER.update({"kb:%d" % n: "layerRead" for n in range(1, 10)})
_SHIFT = {0x10, 0xA0, 0xA1}


def locked():
	"""Mail must never be readable from the lock screen."""
	if globalVars.appArgs.secure:
		return True
	try:
		from winAPI.sessionTracking import isLockScreenModeActive
		return isLockScreenModeActive()
	except ImportError:
		return False


def _modifiers(gesture):
	return {m[0] for m in (getattr(gesture, "modifiers", None) or ())}


def _latin(gesture):
	"""Layer key from the physical key, so it also works under the Thai layout."""
	vk = getattr(gesture, "vkCode", None)
	mods = _modifiers(gesture)
	if vk is None or not mods <= _SHIFT:
		return None
	if 0x60 <= vk <= 0x69:
		vk -= 0x30
	if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
		return ("shift+" if mods else "") + chr(vk).lower()
	return None


def quietNow(hour=None):
	if not conf()["quiet"]:
		return False
	hour = time.localtime().tm_hour if hour is None else hour
	start, end = conf()["quietFrom"], conf()["quietTo"]
	return start <= hour < end if start <= end else hour >= start or hour < end


def _log(text, error=None):
	# Never log message contents, addresses or passwords
	log.warning("MailAssist: %s" % text, exc_info=error)


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	scriptCategory = "MailAssist"

	def __init__(self):
		super().__init__()
		self._active = False
		self.service = None
		self._account = None
		self.showAll = False
		self.undoStack = []  # [(what was done, function)]
		self._menuItem = None
		self._panel = None
		if globalVars.appArgs.secure or globalVars.appArgs.launcher:
			return
		from .ui.reader import cleanTemp
		from .ui.settings import MailAssistPanel
		try:
			cleanTemp()
		except OSError:
			pass
		folder = storage.defaultDir()
		self.service = Service(folder, AccountStore(folder, readDefaults(os.path.join(os.path.dirname(__file__), "clients.json"))), conf()["offlineDays"], self._deliver, self.onSent, _log,
			conf()["checkMinutes"], self.onBackground)
		MailAssistPanel.plugin = self
		self._panel = MailAssistPanel
		gui.settingsDialogs.NVDASettingsDialog.categoryClasses.append(MailAssistPanel)
		menu = gui.mainFrame.sysTrayIcon.toolsMenu
		self._menuItem = menu.Append(wx.ID_ANY, L("&MailAssist - บัญชีอีเมล...", "&MailAssist e-mail accounts..."))
		gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, lambda e: self.showAccounts(), self._menuItem)

	def _deliver(self, fn, *args):
		wx.CallAfter(self._call, fn, *args)

	def _call(self, fn, *args):
		if self.service is None:
			return
		try:
			fn(*args)
		except Exception:
			log.error("MailAssist: callback failed", exc_info=True)

	def terminate(self):
		service, self.service = self.service, None
		if service:
			from .ui.accountsDialog import AccountsDialog
			from .ui.composer import Composer
			from .ui.mailbox import Mailbox
			for window in list(Composer.windows):
				try:
					window.saveDraft()
					window._finish()
				except Exception:
					log.error("MailAssist: draft not saved", exc_info=True)
			for window in (Mailbox.instance, AccountsDialog.instance):
				if window:
					window.Close(True)
			service.terminate()
		if self._panel:
			self._panel.plugin = None
			try:
				gui.settingsDialogs.NVDASettingsDialog.categoryClasses.remove(self._panel)
			except ValueError:
				pass
		if self._menuItem:
			try:
				gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._menuItem)
			except Exception:
				pass
		super().terminate()

	# ------------------------------------------------------------ used by the windows

	def currentAccount(self):
		if self._account not in self.service.workers:
			self._account = next(iter(self.service.workers), None)
		return self._account

	def setCurrentAccount(self, accountId, showAll=False):
		self._account = accountId
		self.showAll = showAll

	def remember(self, text, fn):
		self.undoStack = self.undoStack[-19:] + [(text, fn)]

	def undoLast(self):
		if self.undoStack:
			self.undoStack.pop()[1]()
		else:
			feedback.play("empty")
			feedback.say(L("ไม่มีอะไรให้เลิกทำ", "Nothing to undo"))

	def moveBack(self, moved):
		"""Undo a move that may have touched several accounts."""
		moved = [m for m in moved if m["account"] in self.service.workers]
		left, errors = [len(moved)], []

		def done(_result, error):
			left[0] -= 1
			if error:
				errors.append(error)
			if left[0]:
				return
			self._refill()
			if errors:
				feedback.error(errorText(errors[0]))
			else:
				feedback.notify(L("เลิกทำแล้ว ย้ายเมลกลับที่เดิม", "Undone. Messages are back"))
		for m in moved:
			self.service.workers[m["account"]].moveBack(m, done)

	def _refill(self):
		from .ui.mailbox import Mailbox
		box = Mailbox.instance
		if box and box.results is None:
			box.fill()

	def onBackground(self, accountId, result, error):
		if error or locked():
			return
		self._refill()
		new = [e for e in result["new"] if "\\Seen" not in e["flags"]]
		mode = conf()["newMail"]
		if mode == "vip":
			new = [e for e in new if self.service.prefs.isVip(e["from"][1])]
		if not new or mode == "off" or quietNow():
			return
		feedback.play("notify")
		if mode == "sound":
			return
		new.sort(key=lambda e: e["date"], reverse=True)
		if len(new) == 1:
			text = L("เมลใหม่จาก %s: %s", "New mail from %s: %s") % (senderName(new[0]), new[0]["subject"] or L("ไม่มีหัวเรื่อง", "no subject"))
		else:
			names = list(dict.fromkeys(senderName(e) for e in new))[:3]
			text = L("เมลใหม่ %d ฉบับ จาก %s", "%d new messages from %s") % (len(new), ", ".join(names))
		if len(self.service.workers) > 1:
			text += ", " + self.service.store.get(accountId)["email"]
		feedback.say(text)

	def accountsChanged(self):
		"""The open mailbox refers to workers that no longer exist."""
		self.undoStack = []
		from .ui.mailbox import Mailbox
		if Mailbox.instance:
			Mailbox.instance.Close(True)

	def applySettings(self):
		self.service.minutes = conf()["checkMinutes"]
		if self.service.days != conf()["offlineDays"]:
			self.accountsChanged()
			self.service.setDays(conf()["offlineDays"])

	def showAccounts(self, add=False):
		from .ui.accountsDialog import AccountsDialog
		AccountsDialog.open(self, add)

	def openComposer(self, data):
		from .ui.composer import Composer
		feedback.play("open")
		feedback.show(Composer(gui.mainFrame, self, data))

	def compose(self, accountId=None):
		from .ui.composer import emptyData
		self.openComposer(emptyData(accountId or self.currentAccount()))

	def diagnostics(self):
		"""For problem reports. Contains no addresses, subjects or passwords."""
		import platform
		import addonHandler
		import buildVersion
		try:
			version = addonHandler.getCodeAddon().manifest["version"]
		except Exception:
			version = "?"
		c = conf()
		lines = ["MailAssist %s, NVDA %s, Windows %s" % (version, buildVersion.version, platform.version()),
			"offlineDays=%s checkMinutes=%s newMail=%s sendDelay=%s" % (c["offlineDays"], c["checkMinutes"], c["newMail"], c["sendDelay"])]
		for n, a in enumerate(self.service.store.all(), 1):
			w = self.service.workers.get(a["id"])
			if not w:
				continue
			state = w.cache.state("INBOX")
			age = "%d min ago" % ((time.time() - w.lastSync) / 60) if w.lastSync else "never"
			lines.append("Account %d: provider=%s auth=%s folders=%d inbox=%d/%d sync=%s error=%s certificate=%s" % (n, a["provider"], a["auth"],
				len(w.cache.folders()), len(state.entries), state.total, age, w.error.code if w.error else "none",
				getattr(w._conn, "issuer", "") or "?"))
		lines.append("Outbox: " + (", ".join("%s %s" % (i["state"], i["error"] or "-") for i in self.service.outbox.list()) or "empty"))
		return "\n".join(lines)

	def copyDiagnostics(self):
		api.copyToClip(self.diagnostics())
		feedback.notify(L("คัดลอกข้อมูลวินิจฉัยแล้ว ไม่มีที่อยู่อีเมลหรือเนื้อหาเมล", "Diagnostics copied. They contain no addresses or mail text"))

	def showHelp(self):
		import ui
		from .help import helpText
		ui.browseableMessage(helpText(), L("คีย์ลัด MailAssist", "MailAssist keys"), closeButton=True, copyButton=True)

	def onSent(self, item, error):
		subject = item["subject"] or L("ไม่มีหัวเรื่อง", "no subject")
		if not error:
			if item["refused"]:
				feedback.error(L("ส่งแล้ว แต่เซิร์ฟเวอร์ไม่รับผู้รับเหล่านี้: %s", "Sent, but these recipients were refused: %s") % ", ".join(item["refused"]))
			else:
				feedback.notify(L("ส่งแล้ว: %s", "Sent: %s") % subject)
		elif error.code == "network":
			if item["tries"] == 1:
				feedback.notify(L("ยังส่งไม่ได้ เก็บไว้ในกล่องขาออกและจะลองใหม่เอง: %s", "Cannot send yet; kept in the outbox and will be retried: %s") % subject, "error")
		else:
			feedback.error(L("ส่งไม่สำเร็จ: %s. %s. เมลอยู่ในกล่องขาออก", "Not sent: %s. %s. The message is in the outbox") % (subject, errorText(error)))
		from .ui.mailbox import OUTBOX, Mailbox
		if Mailbox.instance and Mailbox.instance.raw == OUTBOX:
			Mailbox.instance.fill()

	# ------------------------------------------------------------ layer

	def getScript(self, gesture):
		if not self._active:
			return super().getScript(gesture)
		if getattr(gesture, "isModifier", False):
			return super().getScript(gesture)
		found = super().getScript(gesture)
		if not found:
			name = LAYER.get("kb:%s" % _latin(gesture))
			found = getattr(self, "script_" + name) if name else None
		self._finish()
		if found:
			return found
		if _modifiers(gesture) - _SHIFT:
			feedback.play("empty")
			return super().getScript(gesture)
		return self.script_layerUnknown

	def _finish(self):
		self._active = False
		self.clearGestureBindings()
		self.bindGestures(self.__gestures)

	@script(description=L("เข้าสู่คำสั่ง MailAssist แล้วกดปุ่มถัดไป เช่น I เปิดกล่องจดหมาย H ดูทั้งหมด",
		"MailAssist commands: then press I for the inbox or H for the full list"), gesture="kb:NVDA+windows+m")
	def script_layer(self, gesture):
		if not self.service or locked():
			return
		if self._active:
			self._finish()
			feedback.play("empty")
			return
		self._active = True
		self.bindGestures(LAYER)
		feedback.play("layer")
		if conf()["feedback"] == "speech":
			feedback.say("MailAssist")

	def script_layerUnknown(self, gesture):
		feedback.error(L("ไม่มีคำสั่งสำหรับปุ่มนี้ กด NVDA+Windows+M แล้ว H เพื่อดูทั้งหมด", "No command on this key. Press NVDA+Windows+M then H for the list"))

	def script_layerCancel(self, gesture):
		feedback.play("empty")

	def _ready(self):
		"""Also guards the commands when the user gave them their own keys."""
		if not self.service or locked():
			return False
		if self.service.workers:
			return True
		feedback.say(L("ยังไม่มีบัญชีอีเมล เปิดหน้าต่างเพิ่มบัญชี", "No e-mail account yet. Opening the account window"))
		wx.CallAfter(self.showAccounts, True)
		return False

	def _mailbox(self, then=None):
		def run():
			from .ui.mailbox import Mailbox
			dlg = Mailbox.open(self)
			if then:
				then(dlg)
		if self._ready():
			wx.CallAfter(run)

	@script(description=L("เปิดกล่องจดหมาย", "Open the inbox"))
	def script_layerInbox(self, gesture):
		self._mailbox(lambda dlg: dlg.raw != "INBOX" and dlg.useFolder("INBOX"))

	@script(description=L("ค้นหาเมล", "Search mail"))
	def script_layerSearch(self, gesture):
		self._mailbox(lambda dlg: wx.CallAfter(dlg.search))

	@script(description=L("เปิดร่างในเครื่องนี้", "Open drafts on this computer"))
	def script_layerDrafts(self, gesture):
		self._mailbox(lambda dlg: dlg.useFolder("*drafts"))

	@script(description=L("เปิดกล่องขาออก", "Open the outbox"))
	def script_layerOutbox(self, gesture):
		self._mailbox(lambda dlg: dlg.useFolder("*outbox"))

	@script(description=L("เขียนเมลใหม่", "Write a new message"))
	def script_layerNew(self, gesture):
		if self._ready():
			wx.CallAfter(self.compose)

	@script(description=L("จัดการบัญชีอีเมล", "Manage e-mail accounts"))
	def script_layerAccounts(self, gesture):
		if self.service and not locked():
			wx.CallAfter(self.showAccounts)

	@script(description=L("สลับบัญชีอีเมล", "Switch to the next e-mail account"))
	def script_layerAccount(self, gesture):
		if not self._ready():
			return
		ids = list(self.service.workers)
		self._account = ids[(ids.index(self.currentAccount()) + 1) % len(ids)]
		account = self.service.store.get(self._account)
		unread = sum("\\Seen" not in e["flags"] for _a, e in self.service.inbox(self._account))
		feedback.say(L("%s ยังไม่อ่าน %d", "%s, %d unread") % (account["email"], unread))
		from .ui.mailbox import Mailbox
		if Mailbox.instance:
			wx.CallAfter(Mailbox.instance.useAccount, self._account)

	@script(description=L("สรุปเมลที่ยังไม่อ่านของทุกบัญชี", "Summary of unread mail in every account"))
	def script_layerUnread(self, gesture):
		if not self._ready():
			return
		parts, newest = [], []
		for account in self.service.store.all():
			worker = self.service.workers.get(account["id"])
			if not worker:
				continue
			unread = [e for _a, e in self.service.inbox(account["id"]) if "\\Seen" not in e["flags"]]
			newest += unread
			text = L("%s ยังไม่อ่าน %d", "%s, %d unread") % (account["email"], len(unread))
			if worker.error:
				text += ", " + errorText(worker.error)
			parts.append(text)
		newest.sort(key=lambda e: e["date"], reverse=True)
		for e in newest[:3]:
			parts.append("%s: %s" % (senderName(e), e["subject"] or L("ไม่มีหัวเรื่อง", "no subject")))
		feedback.say(". ".join(parts))

	@script(description=L("รับเมลใหม่ตอนนี้", "Check for mail now"))
	def script_layerSync(self, gesture):
		if not self._ready():
			return
		feedback.say(L("กำลังตรวจเมล", "Checking mail"))
		left, new, errors = [len(self.service.workers)], [0], []

		def done(result, error):
			left[0] -= 1
			if error:
				errors.append(errorText(error))
			else:
				new[0] += len(result["new"])
			if left[0] == 0:
				text = L("เมลใหม่ %d ฉบับ", "%d new messages") % new[0]
				if errors:
					feedback.error(". ".join([text] + list(dict.fromkeys(errors))))
				else:
					feedback.notify(text, "notify" if new[0] else "success")
		for worker in list(self.service.workers.values()):
			worker.sync("INBOX", done)

	@script(description=L("ยกเลิกการส่งเมลล่าสุดที่ยังรอส่ง", "Undo sending the latest waiting message"))
	def script_layerUndoSend(self, gesture):
		if not self._ready():
			return
		item = self.service.outbox.cancel()
		if not item:
			feedback.play("empty")
			feedback.say(L("ไม่มีเมลที่รอส่ง", "No message is waiting to be sent"))
			return
		feedback.notify(L("ยกเลิกการส่งแล้ว เปิดกลับมาให้แก้ไข", "Sending cancelled. Opening the message again"))
		data = self.service.drafts.get(item["draft"])
		if data:
			wx.CallAfter(self.openComposer, data)

	@script(description=L("รับเมลแล้วคัดลอกรหัส OTP ล่าสุด", "Check for mail and copy the latest one-time code"))
	def script_layerCode(self, gesture):
		if not self._ready():
			return
		feedback.say(L("กำลังหารหัส", "Looking for a code"))
		workers = list(self.service.workers.values())
		left, errors = [len(workers)], []

		def synced(_result, error):
			left[0] -= 1
			if error:
				errors.append(error)
			if left[0] == 0:
				limit = time.time() - 1800
				look([x for x in self.service.inbox()[:15] if x[1]["date"] >= limit])

		def look(rest):
			if locked():
				return
			if not rest:
				if errors:
					feedback.error(errorText(errors[0]))
				else:
					feedback.play("empty")
					feedback.say(L("ไม่พบรหัสในเมล 30 นาทีล่าสุด", "No code in mail from the last 30 minutes"))
				return
			accountId, entry = rest[0]

			def ready(message, _error):
				code = message and safety.findCode(message)
				if not code:
					look(rest[1:])
					return
				api.copyToClip(code)
				feedback.notify(L("คัดลอกรหัส %s จาก %s แล้ว", "Copied code %s from %s") % (" ".join(code), senderName(entry)))
			self.service.workers[accountId].message("INBOX", entry["uid"], ready)
		for worker in workers:
			worker.sync("INBOX", synced)

	def script_layerRead(self, gesture):
		if not self._ready():
			return
		n = int((_latin(gesture) or "1")[-1])
		mail = self.service.inbox()
		if len(mail) < n:
			feedback.say(L("ไม่มีเมลลำดับที่ %d", "There is no message %d") % n)
			return
		accountId, entry = mail[n - 1]
		head = describe(entry)
		if len(self.service.workers) > 1:
			head += ", " + self.service.store.get(accountId)["email"]
		feedback.say(head)

		def ready(message, error):
			if locked():
				return
			if error:
				feedback.error(errorText(error))
			else:
				feedback.say(mime.splitQuoted(message.text)[0][:800] or L("ไม่มีข้อความ", "Empty message"))
		self.service.workers[accountId].message("INBOX", entry["uid"], ready)
	script_layerRead.__doc__ = L("อ่านเมลล่าสุดลำดับที่ 1 ถึง 9", "Read the latest message, 1 to 9")

	@script(description=L("คำสั่งทั้งหมดของ MailAssist", "All MailAssist commands"))
	def script_layerHelp(self, gesture):
		if self.service and not locked():
			wx.CallAfter(self.showHelp)

	__gestures = {}
