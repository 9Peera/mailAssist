# MailAssist - main window
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import time

import wx
from gui import guiHelper

from .. import feedback
from ..core import mime, safety
from ..lang import L, conf, describe, errorText, folderLabel, formatDate, senderName
from . import extras
from .composer import Composer, forwardData, replyData
from .reader import ListDialog, Reader

OUTBOX, DRAFTS, ALL = "*outbox", "*drafts", "*all"
STATES = {
	"waiting": ("รอส่ง", "waiting"), "sending": ("กำลังส่ง", "sending"),
	"failed": ("ส่งไม่สำเร็จ", "failed"), "unsure": ("ไม่แน่ใจว่าส่งแล้วหรือไม่", "may or may not have been sent"),
}


class MessageList(wx.ListCtrl):
	def __init__(self, parent, **kw):
		super().__init__(parent, style=wx.LC_REPORT | wx.LC_VIRTUAL | wx.LC_NO_HEADER, **kw)
		self.InsertColumn(0, "", width=1200)
		self.rows = []

	def OnGetItemText(self, item, column):
		return self.rows[item] if item < len(self.rows) else ""

	def chosen(self):
		found, i = [], self.GetFirstSelected()
		while i >= 0:
			found.append(i)
			i = self.GetNextSelected(i)
		return found

	def choose(self, indexes, focus):
		"""Change only what differs, so that NVDA does not repeat an unchanged item."""
		old = set(self.chosen())
		for i in old - set(indexes):
			self.Select(i, 0)
		for i in set(indexes) - old:
			self.Select(i)
		if self.GetFocusedItem() != focus:
			self.Focus(focus)


class SearchDialog(wx.Dialog):
	PERIODS = (0, 7, 30, 90, 365)

	def __init__(self, parent, gmail, everywhere):
		super().__init__(parent, title=L("ค้นหาเมล", "Search mail"))
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.text = helper.addLabeledControl(L("&คำที่ต้องการค้นหา:", "&Words:"), wx.TextCtrl, size=(400, -1))
		self.sender = helper.addLabeledControl(L("&ผู้ส่ง:", "&From:"), wx.TextCtrl, size=(400, -1))
		self.subject = helper.addLabeledControl(L("&หัวเรื่อง:", "&Subject:"), wx.TextCtrl, size=(400, -1))
		self.period = helper.addLabeledControl(L("&ช่วงเวลา:", "&Period:"), wx.Choice, choices=[L("ทั้งหมด", "Any time")]
			+ [L("%d วันล่าสุด", "Last %d days") % d for d in self.PERIODS[1:]])
		self.period.SetSelection(0)
		self.unread = helper.addItem(wx.CheckBox(self, label=L("เฉพาะที่&ยังไม่อ่าน", "&Unread only")))
		self.flagged = helper.addItem(wx.CheckBox(self, label=L("เฉพาะที่ติด&ดาว", "S&tarred only")))
		self.attachment = self.everywhere = self.gmail = None
		if everywhere:
			self.attachment = helper.addItem(wx.CheckBox(self, label=L("เฉพาะที่มีไฟล์แ&นบ", "With &attachments only")))
			self.everywhere = helper.addItem(wx.CheckBox(self, label=L("ค้นใน&ทุกโฟลเดอร์", "Search &all mail")))
			self.everywhere.SetValue(True)
		if gmail:
			self.gmail = helper.addLabeledControl(L("คำสั่งค้นหาแบบ &Gmail เช่น larger:5M:", "&Gmail search operators, for example larger:5M:"),
				wx.TextCtrl, size=(400, -1))
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.text.SetFocus()

	def query(self):
		q = {"text": self.text.GetValue().strip(), "from": self.sender.GetValue().strip(), "subject": self.subject.GetValue().strip(),
			"unread": self.unread.GetValue(), "flagged": self.flagged.GetValue()}
		days = self.PERIODS[self.period.GetSelection()]
		if days:
			q["since"] = time.time() - days * 86400
		if self.attachment:
			q["attachment"] = self.attachment.GetValue()
		if self.gmail:
			q["gmail"] = self.gmail.GetValue().strip()
		q = {k: v for k, v in q.items() if v}
		if q and self.everywhere and self.everywhere.GetValue():
			q["everywhere"] = True
		return q


class Mailbox(wx.Dialog):
	instance = None

	@classmethod
	def open(cls, plugin, accountId=None):
		if cls.instance:
			dlg = cls.instance
			if accountId and (dlg.unified or dlg.worker.id != accountId):
				dlg.useAccount(accountId)
			feedback.show(dlg)
			dlg.list.SetFocus()
			return dlg
		cls.instance = cls(plugin, accountId)
		feedback.play("open")
		feedback.show(cls.instance)
		return cls.instance

	def __init__(self, plugin, accountId=None):
		import gui
		super().__init__(gui.mainFrame, title="MailAssist", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MAXIMIZE_BOX)
		self.plugin = plugin
		self.service = plugin.service
		self.accounts = self.service.store.all()
		self.readers = set()
		self.results = None  # search result while one is shown
		self.items = []
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.accountChoice = helper.addLabeledControl(L("&บัญชี:", "&Account:"), wx.Choice, choices=[])
		self.accountKeys = [a["id"] for a in self.accounts]
		names = [a["email"] for a in self.accounts]
		if len(names) > 1:
			self.accountKeys.insert(0, ALL)
			names.insert(0, L("ทุกบัญชี (กล่องรวม)", "All accounts (unified inbox)"))
		self.accountChoice.Set(names)
		self.accountChoice.Bind(wx.EVT_CHOICE, lambda e: self.useAccount(self.accountKeys[self.accountChoice.GetSelection()]))
		self.folderChoice = helper.addLabeledControl(L("&โฟลเดอร์:", "&Folder:"), wx.Choice, choices=[], size=(400, -1))
		self.folderChoice.Bind(wx.EVT_CHOICE, lambda e: self.useFolder(self.folderKeys[self.folderChoice.GetSelection()]))
		self.list = helper.addLabeledControl(L("รายการเ&มล:", "&Messages:"), MessageList, size=(820, 420))
		self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self.openSelected())
		self.list.Bind(wx.EVT_CONTEXT_MENU, lambda e: self.menu())
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		for label, fn in (
			(L("เ&ปิด", "&Open"), self.openSelected), (L("เ&ขียนใหม่", "&New"), self.compose), (L("&ค้นหา", "&Search"), self.search),
			(L("รี&เฟรช", "&Refresh"), self.refresh), (L("โหลดเมล&เก่าเพิ่ม", "&Load older"), self.older),
			(L("&คำสั่ง", "&Commands"), self.menu), (L("ปิดหน้าต่าง", "Close"), self.Close)):
			b = buttons.addButton(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda e, fn=fn: fn())
		helper.addItem(buttons)
		self.listKeys = {
			("", wx.WXK_DELETE): self.deleteSelected, ("", wx.WXK_SPACE): self.preview, ("", wx.WXK_BACK): self.leaveSearch,
			("c", ord("R")): lambda: self.withMessage(lambda e, m: self.reply(e, m, False)),
			("cs", ord("R")): lambda: self.withMessage(lambda e, m: self.reply(e, m, True)),
			("c", ord("F")): lambda: self.withMessage(self.forward),
			("c", ord("G")): lambda: self.withEntries(self.toggleFlag),
			("c", ord("U")): lambda: self.withEntries(self.toggleRead),
			("cs", ord("A")): lambda: self.withEntries(lambda e: self.moveTo(e, role="archive")),
			("cs", ord("V")): lambda: self.withEntries(self.chooseMove),
			("cs", ord("J")): lambda: self.withEntries(self.junk),
			("cs", ord("L")): lambda: self.withEntries(self.editLabels), ("cs", ord("P")): lambda: self.withEntries(self.toggleVip),
			("cs", ord("U")): lambda: self.withMessage(self.unsubscribe),
			("c", ord("A")): self.selectAll, ("c", ord("Z")): self.undo,
		}
		self.keys = {
			("c", ord("N")): self.compose, ("c", ord("E")): self.search, ("", wx.WXK_F5): self.refresh,
			("c", wx.WXK_F5): self.older, ("", wx.WXK_F1): plugin.showHelp, ("", wx.WXK_ESCAPE): self.escape,
			("c", ord("1")): self.accountChoice.SetFocus, ("c", ord("2")): self.folderChoice.SetFocus,
			("c", ord("3")): self.list.SetFocus,
		}
		self.Bind(wx.EVT_CHAR_HOOK, self.onKey)
		self.Bind(wx.EVT_CLOSE, self.onClose)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.worker = None
		self.unified = False
		self.useAccount(accountId or (ALL if plugin.showAll and ALL in self.accountKeys else plugin.currentAccount()))
		self.list.SetFocus()

	# ------------------------------------------------------------ account and folder

	def useAccount(self, accountId):
		self.unified = accountId == ALL and ALL in self.accountKeys
		if self.unified:
			accountId = self.plugin.currentAccount()
		elif accountId not in self.service.workers:
			accountId = next(iter(self.service.workers))
		self.worker = self.service.workers[accountId]
		self.plugin.setCurrentAccount(accountId, self.unified)
		self.accountChoice.SetSelection(self.accountKeys.index(ALL if self.unified else accountId))
		self.raw = "INBOX"
		self._fillFolders()
		worker = self.worker

		def loaded(_folders, error):
			if self and not error and self.worker is worker:
				self._fillFolders()
		if not self.unified:
			worker.loadFolders(loaded)
		self.useFolder("INBOX")

	def _fillFolders(self):
		rank = ["inbox", "flagged", "important", "sent", "drafts", "archive", "all", "junk", "trash"]
		folders = (not self.unified and self.worker.cache.folders()) or [{"raw": "INBOX", "name": "INBOX", "role": "inbox", "select": True}]
		folders.sort(key=lambda f: (rank.index(f["role"]) if f["role"] in rank else 50, f["name"].lower()))
		keys = [f["raw"] for f in folders]
		names = [folderLabel(f) for f in folders]
		keys[1:1] = [DRAFTS, OUTBOX]
		names[1:1] = [L("ร่างในเครื่องนี้", "Drafts on this computer"), L("กล่องขาออก", "Outbox")]
		if names != self.folderChoice.GetStrings():
			self.folderChoice.Set(names)
		self.folderKeys = keys
		if self.raw in keys:
			self.folderChoice.SetSelection(keys.index(self.raw))

	def folderName(self):
		i = self.folderKeys.index(self.raw) if self.raw in self.folderKeys else -1
		return self.folderChoice.GetString(i) if i >= 0 else self.raw

	def useFolder(self, raw):
		self.raw = raw
		self.results = None
		if raw in self.folderKeys:
			self.folderChoice.SetSelection(self.folderKeys.index(raw))
		self.fill(0)
		if raw not in (OUTBOX, DRAFTS):
			self.refresh(quiet=bool(self.items))
		elif not self.items:
			feedback.say(L("ไม่มีรายการ", "No items"))

	def _outgoing(self):
		folder = next((f for f in self.worker.cache.folders() if f["raw"] == self.raw), None)
		return bool(folder) and folder["role"] == "sent"

	# ------------------------------------------------------------ list

	def _key(self, item):
		return (item.get("acc"), item["uid"]) if "uid" in item else item.get("id")

	def fill(self, focus=None):
		"""Redraw the list. The focused message stays focused, wherever it moved."""
		oldItems = self.items
		chosen = {self._key(oldItems[i]) for i in self.list.chosen() if i < len(oldItems)}
		old = self.selected()
		oldIndex = max(0, self.list.GetFirstSelected())
		if self.results is not None:
			self.items = self.results["entries"]
		elif self.raw == OUTBOX:
			self.items = [i for i in self.service.outbox.list()]
		elif self.raw == DRAFTS:
			self.items = self.service.drafts.list({i.get("draft") for i in self.service.outbox.list()})
		elif self.unified:
			self.items = [e for _a, e in self.service.inbox()]
		else:
			self.items = self.worker.cache.state(self.raw).sorted()
			for e in self.items:
				e["acc"] = self.worker.id
		if self.raw == OUTBOX and self.results is None:
			rows = [", ".join([L(*STATES[i["state"]]), i["subject"] or L("ไม่มีหัวเรื่อง", "no subject"), L("ถึง ", "to ") + i.get("to", "")[:80]])
				for i in self.items]
		elif self.raw == DRAFTS and self.results is None:
			rows = [", ".join([i["subject"][:120] or L("ไม่มีหัวเรื่อง", "no subject"), L("ถึง ", "to ") + (i["to"][:80] or "-"), formatDate(i["saved"])])
				for i in self.items]
		else:
			outgoing = self._outgoing()
			vip = self.service.prefs.isVip
			rows = [describe(e, outgoing=outgoing) + (L(", คนสำคัญ", ", important person") if vip(e["from"][1]) else "") for e in self.items]
			if self.unified:
				emails = {a["id"]: a["email"] for a in self.accounts}
				rows = ["%s, %s" % (row, emails.get(e["acc"], "")) for row, e in zip(rows, self.items)]
		self.list.rows = rows
		self.list.SetItemCount(len(rows))
		if rows:
			keep = [n for n, i in enumerate(self.items) if self._key(i) in chosen] if focus is None else []
			index = focus
			if index is None:
				key = old and self._key(old)
				index = next((n for n, i in enumerate(self.items) if self._key(i) == key), oldIndex)
			index = min(index, len(rows) - 1)
			self.list.choose(keep or [index], index)
			self.list.EnsureVisible(index)
			self.list.RefreshItems(0, len(rows) - 1)
		place = L("ผลการค้นหา", "Search results") if self.results is not None else self.folderName()
		self.SetTitle("%s (%d) - %s - MailAssist" % (place, len(rows),
			L("ทุกบัญชี", "All accounts") if self.unified else self.worker.account.get("email", "")))

	def selected(self):
		"""The item for commands that work on one message."""
		chosen = self.list.chosen()
		i = chosen[0] if len(chosen) == 1 else self.list.GetFocusedItem()
		if i < 0 and chosen:
			i = chosen[0]
		return self.items[i] if 0 <= i < len(self.items) else None

	def _mailRaw(self, entry):
		return entry["raw"] if self.results is not None else self.raw

	def _workerOf(self, entry):
		return self.service.workers.get(entry.get("acc")) or self.worker

	def _groups(self, entries):
		"""[(worker, folder, entries)]: one server request each."""
		groups = {}
		for e in entries:
			groups.setdefault((self._workerOf(e).id, self._mailRaw(e)), []).append(e)
		return [(self.service.workers[acc], raw, found) for (acc, raw), found in groups.items()]

	def withEntry(self, fn):
		entry = self.selected()
		if entry is None or "uid" not in entry:
			feedback.play("empty")
			feedback.say(L("ไม่ได้เลือกเมล", "No message selected"))
			return
		fn(entry)

	def withEntries(self, fn):
		entries = [self.items[i] for i in self.list.chosen() if i < len(self.items) and "uid" in self.items[i]]
		if len(entries) > 1:
			fn(entries)
		else:
			self.withEntry(lambda e: fn([e]))

	def selectAll(self):
		if self.items:
			self.list.choose(range(len(self.items)), max(0, self.list.GetFocusedItem()))
			feedback.say(L("เลือกทั้งหมด %d ฉบับ", "All %d messages selected") % len(self.items))

	def withMessage(self, fn):
		self.withEntry(lambda entry: self.fetch(entry, lambda message: fn(entry, message)))

	def neighbour(self, entry, offset):
		i = next((n for n, e in enumerate(self.items) if self._key(e) == self._key(entry)), None)
		if i is None or not 0 <= i + offset < len(self.items):
			return None
		self.list.choose([i + offset], i + offset)
		return self.items[i + offset]

	# ------------------------------------------------------------ loading

	def refresh(self, quiet=False, more=0):
		if self.raw in (OUTBOX, DRAFTS):
			self.fill()
			return
		if self.results is not None:
			self.leaveSearch()
			return
		raw, worker, before, unified = self.raw, self.worker, len(self.items), self.unified
		busy = None if quiet else feedback.Busy(L("กำลังโหลด", "Loading"))

		def done(result, error):
			if busy:
				busy.done()
			if not self or self.worker is not worker or self.unified != unified or self.raw != raw or self.results is not None:
				return
			if error:
				if quiet and error.code == "network":
					feedback.say(L("ออฟไลน์ แสดงเมลที่เก็บไว้", "Offline, showing saved mail"))
				else:
					feedback.error(errorText(error))
				return
			self._fillFolders()
			self.fill()
			new = len(result["new"])
			if more:
				added = len(self.items) - before
				feedback.say(L("โหลดเพิ่ม %d ฉบับ", "%d more messages") % added if added > 0 else L("ไม่มีเมลเก่ากว่านี้", "No older messages"))
			elif new:
				feedback.notify(L("เมลใหม่ %d ฉบับ", "%d new messages") % new, "notify")
			elif not quiet:
				unread = sum("\\Seen" not in e["flags"] for e in self.items)
				feedback.say(L("%d ฉบับ ยังไม่อ่าน %d", "%d messages, %d unread") % (len(self.items), unread)
					if self.items else L("ไม่มีเมล", "No messages"))
		if not unified:
			worker.sync(raw, done, more)
			return
		workers = list(self.service.workers.values())
		left, new, errors = [len(workers)], [], []

		def one(result, error):
			left[0] -= 1
			if error:
				errors.append(error)
			else:
				new.extend(result["new"])
			if left[0] == 0:
				# One account that fails must not hide the others
				done({"new": new}, errors[0] if len(errors) == len(workers) else None)
				if errors and len(errors) < len(workers) and not quiet:
					feedback.error(errorText(errors[0]))
		for w in workers:
			w.sync(raw, one, more)

	def older(self):
		if self.results is None and self.raw not in (OUTBOX, DRAFTS):
			self.refresh(more=100)

	def fetch(self, entry, done):
		busy = feedback.Busy(L("กำลังเปิดเมล", "Opening message"))

		def ready(message, error):
			busy.done()
			if not self:
				return
			if error:
				feedback.error(errorText(error))
			else:
				done(message)
		self._workerOf(entry).message(self._mailRaw(entry), entry["uid"], ready)

	# ------------------------------------------------------------ opening

	def openSelected(self):
		item = self.selected()
		if item is None:
			return
		if self.results is None and self.raw == DRAFTS:
			self._openDraft(item["id"])
		elif self.results is None and self.raw == OUTBOX:
			self.outboxMenu(item)
		else:
			self.fetch(item, lambda message: self._openReader(item, message))

	def _openReader(self, entry, message):
		reader = Reader(self, entry, message)
		self.readers.add(reader)
		self.markRead(entry)
		feedback.show(reader)

	def markRead(self, entry):
		if "\\Seen" not in entry["flags"]:
			self._flag([entry], "\\Seen", True, None)

	def preview(self):
		self.withMessage(lambda entry, m: feedback.say(
			mime.splitQuoted(m.text)[0][:1500] or L("ไม่มีข้อความ", "Empty message")))

	# ------------------------------------------------------------ writing

	def _origin(self, entry):
		raw, worker = self._mailRaw(entry), self._workerOf(entry)
		return {"account": worker.id, "raw": raw, "validity": worker.cache.state(raw).validity, "uid": entry["uid"]}

	def compose(self):
		self.plugin.compose(self.worker.id)

	def reply(self, entry, message, everyone):
		self._compose(replyData(self._workerOf(entry).id, message, everyone, [a["email"] for a in self.accounts], self._origin(entry)))

	def forward(self, entry, message):
		self._compose(forwardData(self._workerOf(entry).id, message, self._origin(entry)))

	def _compose(self, data):
		self.plugin.openComposer(data)

	def _openDraft(self, draftId):
		for window in Composer.windows:
			if window.draftId == draftId:
				window.Raise()
				return
		data = self.service.drafts.get(draftId)
		if data:
			self._compose(data)

	def outboxMenu(self, item):
		def closeAnd(fn):
			def run(dlg, _i):
				dlg.EndModal(wx.ID_CANCEL)
				fn()
				self.fill()
			return run

		def edit():
			if self.service.outbox.cancel(item["id"]):
				self._openDraft(item["draft"])
			else:
				feedback.error(L("ส่งไปแล้วหรือกำลังส่ง ยกเลิกไม่ได้", "Already sent or being sent"))
		status = L(*STATES[item["state"]])
		if item.get("error"):
			status += ". " + errorText(type("E", (), {"code": item["error"], "detail": item.get("detail", "")}))
		feedback.modal(ListDialog(self, L("กล่องขาออก", "Outbox"), L("สถานะ:", "Status:"), [status], [
			(L("แ&ก้ไขแทนการส่ง", "&Edit instead of sending"), closeAnd(edit)),
			(L("&ส่งทันที", "&Send now"), closeAnd(lambda: self.service.outbox.retry(item["id"])))]))

	# ------------------------------------------------------------ changing messages

	def _flag(self, entries, flag, on, text, remember=True):
		"""text: what to say, or None for a silent change."""
		changed = [e for e in entries if (flag in e["flags"]) != on]
		if not changed:
			if text:
				feedback.say(text)
			return
		groups = self._groups(changed)
		left, errors = [len(groups)], []

		def finish(found, error):
			left[0] -= 1
			if error:
				errors.append(error)
			else:
				for e in found:
					e["flags"] = [f for f in e["flags"] if f != flag] + ([flag] if on else [])
			if left[0]:
				return
			if self:
				self.fill()
			if not text:
				return
			if errors:
				feedback.error(errorText(errors[0]))
				return
			if remember:
				self.plugin.remember(text, lambda: self and self._flag(changed, flag, not on, L("เลิกทำแล้ว", "Undone"), False))
			feedback.notify(text + self._count(changed))
		for worker, raw, found in groups:
			worker.setFlag(raw, [e["uid"] for e in found], flag, on, lambda _r, error, found=found: finish(found, error))

	@staticmethod
	def _count(entries):
		return L(" %d ฉบับ", ", %d messages") % len(entries) if len(entries) > 1 else ""

	def toggleFlag(self, entries):
		on = any("\\Flagged" not in e["flags"] for e in entries)
		self._flag(entries, "\\Flagged", on, L("ติดดาวแล้ว", "Starred") if on else L("เอาดาวออกแล้ว", "Star removed"))

	def toggleRead(self, entries):
		on = any("\\Seen" not in e["flags"] for e in entries)
		self._flag(entries, "\\Seen", on, L("ทำเครื่องหมายว่าอ่านแล้ว", "Marked as read") if on else L("ทำเครื่องหมายว่ายังไม่อ่าน", "Marked as unread"))

	def toggleVip(self, entries):
		"""One person at a time: the first selected message."""
		address = entries[0]["from"][1]
		if not address:
			return
		on = self.service.prefs.toggleVip(address)
		self.fill()
		feedback.notify((L("เพิ่ม %s เป็นคนสำคัญแล้ว", "%s is now an important person") if on
			else L("เอา %s ออกจากคนสำคัญแล้ว", "%s is no longer an important person")) % senderName(entries[0]))

	def unsubscribe(self, entry, message):
		extras.unsubscribe(self, self.plugin, self._workerOf(entry).id, message, bool(safety.check(message, self.service.known())))

	def editLabels(self, entries):
		groups = self._groups(entries)
		if len(groups) > 1:
			feedback.error(L("แก้ป้ายกำกับได้ทีละบัญชี", "Labels can be changed for one account at a time"))
			return
		worker, raw, found = groups[0]
		busy = feedback.Busy(L("กำลังโหลด", "Loading"))

		def saved(_result, error):
			if error:
				feedback.error(errorText(error))
			else:
				feedback.notify(L("บันทึกป้ายกำกับแล้ว", "Labels saved") + self._count(found))

		def ready(result, error):
			busy.done()
			if not self:
				return
			if error:
				feedback.error(errorText(error))
				return
			dlg = extras.LabelsDialog(self, *result, worker.account.get("auth") == "graph")
			if feedback.modal(dlg) == wx.ID_OK:
				add, remove = dlg.changes()
				if add or remove:
					worker.setLabels(raw, [e["uid"] for e in found], add, remove, saved)
		worker.labels(raw, found[0]["uid"], ready)

	def _account(self):
		return self.worker.account

	def undo(self):
		self.plugin.undoLast()

	def deleteSelected(self):
		item = self.selected()
		if item is not None and self.results is None and self.raw == DRAFTS:
			if feedback.ask(L("ลบร่างนี้ถาวรหรือไม่", "Delete this draft permanently?"), self):
				self.service.drafts.delete(item["id"])
				self.fill()
			return
		if item is not None and self.results is None and self.raw == OUTBOX:
			if feedback.ask(L("ไม่ส่งเมลนี้และเก็บเป็นร่างแทนหรือไม่", "Stop sending this message and keep it as a draft?"), self):
				self.service.outbox.cancel(item["id"])
				self.fill()
			return
		self.withEntries(lambda e: self.moveTo(e, role="trash"))

	def junk(self, entries):
		if feedback.ask((L("ย้ายไปสแปมหรือไม่", "Move to Spam?")) + self._count(entries), self):
			self.moveTo(entries, role="junk")

	def moveTo(self, entries, target=None, role=None, then=None):
		if role == "trash" and conf()["confirmDelete"] and not feedback.ask(
			L("ย้ายไปถังขยะหรือไม่", "Move to Trash?") + self._count(entries), self):
			return
		text = {"trash": L("ย้ายไปถังขยะแล้ว", "Moved to Trash"), "archive": L("เก็บถาวรแล้ว", "Archived"),
			"junk": L("ย้ายไปสแปมแล้ว", "Moved to Spam")}.get(role, L("ย้ายแล้ว", "Moved"))
		groups = self._groups(entries)
		left, moved, errors = [len(groups)], [], []

		def done(result, error, found):
			left[0] -= 1
			if error:
				errors.append(error)
			else:
				moved.append(result)
				if self and self.results is not None:
					gone = {self._key(e) for e in found}
					self.results["entries"] = [e for e in self.results["entries"] if self._key(e) not in gone]
			if left[0]:
				return
			if self:
				self.fill()
			if moved:
				self.plugin.remember(text, lambda: self.plugin.moveBack(moved))
			if errors:
				feedback.error(errorText(errors[0]))
				return
			feedback.notify(text + self._count(entries))
			if then:
				then()
		for worker, raw, found in groups:
			worker.move(raw, [e["uid"] for e in found], target, lambda r, e, found=found: done(r, e, found), role)

	def chooseMove(self, entries):
		groups = self._groups(entries)
		if len({worker.id for worker, _raw, _found in groups}) > 1:
			feedback.error(L("ย้ายไปโฟลเดอร์ได้ทีละบัญชี", "Messages from different accounts cannot go to one folder"))
			return
		worker, raw, _found = groups[0]
		folders = [f for f in worker.cache.folders() if f["raw"] != raw]
		folders.sort(key=lambda f: folderLabel(f).lower())
		if not folders:
			feedback.error(L("ยังไม่ได้โหลดรายชื่อโฟลเดอร์", "The folder list is not loaded yet"))
			return
		dlg = wx.SingleChoiceDialog(self, L("ย้ายไปที่:", "Move to:"), L("ย้ายเมล", "Move message"), [folderLabel(f) for f in folders])
		if feedback.modal(dlg) == wx.ID_OK:
			self.moveTo(entries, target=folders[dlg.GetSelection()]["raw"])

	# ------------------------------------------------------------ search

	def search(self):
		workers = list(self.service.workers.values()) if self.unified else [self.worker]
		google = [w.account.get("provider") in ("gmail", "workspace") for w in workers]
		graph = [w.account.get("auth") == "graph" for w in workers]
		dlg = SearchDialog(self, all(google), any(google) or any(graph))
		if feedback.modal(dlg) != wx.ID_OK:
			return
		query = dlg.query()
		if not query:
			feedback.say(L("ยังไม่ได้ใส่คำค้นหา", "Nothing to search for"))
			return
		raw = "INBOX" if self.raw in (OUTBOX, DRAFTS) else self.raw
		worker, unified = self.worker, self.unified
		busy = feedback.Busy(L("กำลังค้นหา", "Searching"))
		left, results, errors = [len(workers)], [], []

		def done(result, error, acc):
			left[0] -= 1
			if error:
				errors.append(error)
			else:
				results.append(result)
				# Copies, because a message can be in the search result and in a folder at the same time
				result["entries"] = [dict(e, acc=acc, raw=result["raw"]) for e in result["entries"]]
			if left[0]:
				return
			busy.done()
			if not self or self.worker is not worker or self.unified != unified:
				return
			if not results:
				feedback.error(errorText(errors[0]))
				return
			entries = sorted((e for r in results for e in r["entries"]), key=lambda e: e["date"], reverse=True)
			count = sum(r["count"] for r in results)
			if not entries:
				feedback.play("empty")
				feedback.say(L("ไม่พบเมล", "Nothing found"))
				return
			self.results = {"entries": entries}
			self.fill(0)
			self.list.SetFocus()
			text = L("พบ %d ฉบับ", "%d found") % count
			if count > len(entries):
				text += L(" แสดง %d ฉบับล่าสุด", ", showing the newest %d") % len(entries)
			if any(r["local"] for r in results):
				text += L(" บางส่วนค้นเฉพาะเมลที่เก็บในเครื่อง", ", some searched only in mail saved on this computer")
			if errors:
				text += L(" บางบัญชีค้นไม่ได้", ", some accounts could not be searched")
			feedback.say(text + L(" กด Backspace เพื่อกลับ", ". Press Backspace to go back"))
		for w in workers:
			w.search(raw, query, lambda r, e, acc=w.id: done(r, e, acc))

	def leaveSearch(self):
		if self.results is None:
			return
		self.results = None
		self.fill(0)
		feedback.say(self.folderName())

	# ------------------------------------------------------------ keys and menu

	def menu(self):
		menu = wx.Menu()

		def add(label, fn):
			item = menu.Append(wx.ID_ANY, label)
			self.Bind(wx.EVT_MENU, lambda e: fn(), item)
		entry = self.selected()
		k = self.listKeys
		if entry is not None and "uid" in entry:
			seen, starred = "\\Seen" in entry["flags"], "\\Flagged" in entry["flags"]
			for label, fn in (
				(L("เปิด\tEnter", "Open\tEnter"), self.openSelected),
				(L("ตอบกลับ\tCtrl+R", "Reply\tCtrl+R"), k["c", ord("R")]),
				(L("ตอบทั้งหมด\tCtrl+Shift+R", "Reply all\tCtrl+Shift+R"), k["cs", ord("R")]),
				(L("ส่งต่อ\tCtrl+F", "Forward\tCtrl+F"), k["c", ord("F")]),
				(L("ทำเครื่องหมายว่ายังไม่อ่าน\tCtrl+U", "Mark as unread\tCtrl+U") if seen
					else L("ทำเครื่องหมายว่าอ่านแล้ว\tCtrl+U", "Mark as read\tCtrl+U"), k["c", ord("U")]),
				(L("เอาดาวออก\tCtrl+G", "Remove star\tCtrl+G") if starred else L("ติดดาว\tCtrl+G", "Star\tCtrl+G"), k["c", ord("G")]),
				(L("เก็บถาวร\tCtrl+Shift+A", "Archive\tCtrl+Shift+A"), k["cs", ord("A")]),
				(L("ย้ายไปโฟลเดอร์...\tCtrl+Shift+V", "Move to folder...\tCtrl+Shift+V"), k["cs", ord("V")]),
				(L("ย้ายไปสแปม\tCtrl+Shift+J", "Move to Spam\tCtrl+Shift+J"), k["cs", ord("J")]),
				(L("ลบ\tDelete", "Delete\tDelete"), self.deleteSelected),
				(L("ป้ายกำกับหรือหมวดหมู่...\tCtrl+Shift+L", "Labels or categories...\tCtrl+Shift+L"), k["cs", ord("L")]),
				(L("เพิ่มหรือเอาออกจากคนสำคัญ\tCtrl+Shift+P", "Add or remove important person\tCtrl+Shift+P"), k["cs", ord("P")]),
				(L("เลิกรับข่าวสาร...\tCtrl+Shift+U", "Unsubscribe...\tCtrl+Shift+U"), k["cs", ord("U")]),
				(L("สร้างกฎจากผู้ส่งนี้...", "Create a rule for this sender..."), lambda: extras.newRule(self, self.plugin,
					self._workerOf(entry).account, entry["from"][1], self._workerOf(entry).cache.folders()))):
				add(label, fn)
			menu.AppendSeparator()
		if self.plugin.undoStack:
			add(L("เลิกทำ: %s\tCtrl+Z", "Undo: %s\tCtrl+Z") % self.plugin.undoStack[-1][0], self.undo)
		if self.items and "uid" in self.items[0]:
			add(L("เลือกทั้งหมด\tCtrl+A", "Select all\tCtrl+A"), self.selectAll)
		for label, fn in (
			(L("เขียนเมลใหม่\tCtrl+N", "New message\tCtrl+N"), self.compose), (L("ค้นหา...\tCtrl+E", "Search...\tCtrl+E"), self.search),
			(L("รีเฟรช\tF5", "Refresh\tF5"), self.refresh), (L("โหลดเมลเก่าเพิ่ม\tCtrl+F5", "Load older\tCtrl+F5"), self.older),
			(L("ตอบกลับอัตโนมัติ... (%s)", "Automatic reply... (%s)") % self._account().get("email", ""),
				lambda: extras.autoReply(self, self.plugin, self._account())),
			(L("กฎและตัวกรอง... (%s)", "Rules and filters... (%s)") % self._account().get("email", ""),
				lambda: extras.rules(self, self.plugin, self._account(), self.worker.cache.folders())),
			(L("จัดการบัญชี...", "Manage accounts..."), self.plugin.showAccounts), (L("ช่วยเหลือ\tF1", "Help\tF1"), self.plugin.showHelp)):
			add(label, fn)
		self.PopupMenu(menu)
		menu.Destroy()

	def onKey(self, evt):
		key = (feedback.mods(evt), feedback.key(evt))
		fn = self.keys.get(key)
		if fn is None and self.FindFocus() is self.list:
			fn = self.listKeys.get(key)
			if fn is None and key[1] in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not key[0]:
				fn = self.openSelected
		if fn:
			fn()
		else:
			evt.Skip()

	def escape(self):
		if self.results is not None:
			self.leaveSearch()
		else:
			self.Close()

	def onClose(self, evt):
		for reader in list(self.readers):
			reader.Destroy()
		Mailbox.instance = None
		self.Destroy()
