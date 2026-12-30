# MailAssist - writing window
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import os

import wx
from gui import guiHelper

from .. import feedback
from ..core import mime
from ..lang import L, conf, formatDate, formatSize
from . import extras

LIMIT = 25 * 1024 * 1024  # Gmail's limit, close to the others
MANY = 10


def quoteText(message):
	head = L("เมื่อ %s %s เขียนว่า:", "On %s %s wrote:") % (formatDate(message.date, True), mime.formatAddress(*message.sender))
	return head + "\n" + "\n".join(("> " + line).rstrip() for line in message.text.split("\n"))


def _prefix(subject, prefix, old):
	return subject if subject.lower().startswith(old) else prefix + subject


def replyData(accountId, message, everyone, own, origin):
	"""own: the user's addresses, so 'reply all' never writes to the user."""
	own = {a.lower() for a in own}
	first = message.replyTo or [message.sender]
	cc = []
	if message.sender[1].lower() in own:  # answering one's own sent mail: continue with the same people
		first = message.to or first
		cc = message.cc if everyone else []
	elif everyone:
		cc = message.to + message.cc
	seen = {a.lower() for _n, a in first}
	rest = []
	for name, addr in cc:
		if addr.lower() not in seen | own and "@" in addr:
			seen.add(addr.lower())
			rest.append((name, addr))
	return {
		"account": accountId, "to": ", ".join(mime.formatAddress(*p) for p in first),
		"cc": ", ".join(mime.formatAddress(*p) for p in rest), "bcc": "",
		"subject": _prefix(message.subject, "Re: ", "re:"), "body": "", "tail": quoteText(message), "files": [],
		"inReplyTo": message.messageId, "references": message.references,
		"origin": dict(origin, flag="\\Answered") if origin else None,
	}


def forwardData(accountId, message, origin):
	head = "---------- Forwarded message ----------\n" + "\n".join([
		"From: " + mime.formatAddress(*message.sender), "Date: " + formatDate(message.date, True),
		"Subject: " + message.subject, "To: " + ", ".join(mime.formatAddress(*p) for p in message.to)])
	return {
		"account": accountId, "to": "", "cc": "", "bcc": "", "subject": _prefix(message.subject, "Fwd: ", ("fwd:", "fw:")),
		"body": "", "tail": head + "\n\n" + message.text,
		"files": [{"name": f.name, "type": f.contentType, "size": f.size, "data": f.data} for f in message.attachments],
		"inReplyTo": "", "references": "", "origin": dict(origin, flag="$Forwarded") if origin else None,
	}


def emptyData(accountId):
	return {"account": accountId, "to": "", "cc": "", "bcc": "", "subject": "", "body": "", "files": [], "inReplyTo": "",
		"references": "", "origin": None}


class ContactPicker(wx.Dialog):
	def __init__(self, parent, contacts):
		super().__init__(parent, title=L("เลือกผู้ติดต่อ", "Choose a contact"))
		self.contacts = contacts
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.filter = helper.addLabeledControl(L("ค้นหาชื่อหรืออีเมล:", "Search name or address:"), wx.TextCtrl)
		self.list = helper.addLabeledControl(L("ผู้ติดต่อ:", "Contacts:"), wx.ListBox, size=(460, 260))
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.filter.Bind(wx.EVT_TEXT, lambda e: self.fill())
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.EndModal(wx.ID_OK))
		self.fill()
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.filter.SetFocus()

	def fill(self):
		words = self.filter.GetValue().lower().split()
		self.shown = [c for c in self.contacts if all(w in ("%s %s" % c).lower() for w in words)][:200]
		self.list.Set([mime.formatAddress(*c) for c in self.shown])
		if self.shown:
			self.list.SetSelection(0)

	def chosen(self):
		i = self.list.GetSelection()
		return self.shown[i] if i != wx.NOT_FOUND else None


class Composer(wx.Dialog):
	windows = set()

	def __init__(self, parent, plugin, data):
		super().__init__(parent, title=L("เขียนเมล - MailAssist", "New message - MailAssist"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MAXIMIZE_BOX)
		self.plugin = plugin
		self.service = plugin.service
		self.data = data
		self.draftId = data.get("id")
		self.files = list(data["files"])
		self.accounts = self.service.store.all()
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.sender = helper.addLabeledControl(L("ส่ง&จาก:", "&From:"), wx.Choice,
			choices=[mime.formatAddress(a["name"], a["email"]) for a in self.accounts])
		index = next((i for i, a in enumerate(self.accounts) if a["id"] == data["account"]), 0)
		self.sender.SetSelection(index)
		self.to = helper.addLabeledControl(L("&ถึง (Ctrl+K เลือกผู้ติดต่อ):", "&To (Ctrl+K for contacts):"), wx.TextCtrl, size=(620, -1))
		self.cc = helper.addLabeledControl(L("&สำเนา:", "&Cc:"), wx.TextCtrl, size=(620, -1))
		self.bcc = helper.addLabeledControl(L("สำเนา&ลับ:", "&Bcc:"), wx.TextCtrl, size=(620, -1))
		self.subject = helper.addLabeledControl(L("&หัวเรื่อง:", "S&ubject:"), wx.TextCtrl, size=(620, -1))
		self.body = helper.addLabeledControl(L("&ข้อความ:", "&Message:"), wx.TextCtrl,
			style=wx.TE_MULTILINE | wx.TE_RICH2, size=(720, 300))
		self.fileList = helper.addLabeledControl(L("ไฟล์แ&นบ:", "&Attachments:"), wx.ListBox, size=(620, 70))
		self.fileList.Bind(wx.EVT_KEY_DOWN, self.onFileKey)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		for label, fn in (
			(L("ส่&ง", "&Send"), self.send), (L("แ&นบไฟล์...", "A&ttach..."), self.attach),
			(L("&เอาไฟล์ออก", "&Remove attachment"), self.detach), (L("แ&ม่แบบ...", "Tem&plates..."), self.template), (L("&บันทึกร่างและปิด", "Save &draft and close"), self.Close),
			(L("&ทิ้งข้อความนี้", "Discard &message"), self.discard)):
			b = buttons.addButton(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda e, fn=fn: fn())
		helper.addItem(buttons)

		for field in ("to", "cc", "bcc", "subject"):
			getattr(self, field).SetValue(data[field])
		text = data["body"]
		if not self.draftId:
			signature = self.accounts[index].get("signature", "") if self.accounts else ""
			if signature:
				text += "\n\n-- \n" + signature
			if data.get("tail"):
				text += "\n\n" + data["tail"]
		self.body.SetValue(text)
		self.body.SetInsertionPoint(0)
		self._showFiles()
		self._saved = self.snapshot()
		self.Bind(wx.EVT_CHAR_HOOK, self.onKey)
		self.Bind(wx.EVT_CLOSE, self.onClose)
		self.timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda e: self.saveDraft(), self.timer)
		self.timer.Start(20000)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		(self.body if data["to"] and data["subject"] else self.to).SetFocus()
		Composer.windows.add(self)

	# ------------------------------------------------------------ content

	def snapshot(self):
		return [self.sender.GetSelection(), self.to.GetValue(), self.cc.GetValue(), self.bcc.GetValue(),
			self.subject.GetValue(), self.body.GetValue(), [f if isinstance(f, str) else f["name"] for f in self.files]]

	def collect(self):
		for f in self.files:
			if isinstance(f, dict) and "data" in f:
				# Forwarded files go to disk once, encrypted, and the draft only refers to them
				if not self.draftId:
					self.draftId = self.service.drafts.save(None, {})
				f["blob"] = self.service.drafts.putBlob(self.draftId, f.pop("data"))
		return {"account": self.accounts[self.sender.GetSelection()]["id"], "to": self.to.GetValue(), "cc": self.cc.GetValue(),
			"bcc": self.bcc.GetValue(), "subject": self.subject.GetValue(), "body": self.body.GetValue(), "files": self.files,
			"inReplyTo": self.data["inReplyTo"], "references": self.data["references"], "origin": self.data["origin"]}

	def saveDraft(self):
		"""True when something was saved."""
		now = self.snapshot()
		if now == self._saved or not self.accounts:
			return False
		try:
			self.draftId = self.service.drafts.save(self.draftId, self.collect())
		except OSError as e:
			feedback.error(L("บันทึกร่างไม่ได้: %s", "Cannot save the draft: %s") % (e.strerror or e))
			raise
		self._saved = now
		return True

	# ------------------------------------------------------------ attachments

	def _size(self, f):
		try:
			return os.path.getsize(f) if isinstance(f, str) else f["size"]
		except OSError:
			return 0

	def _showFiles(self):
		self.fileList.Set(["%s, %s" % (os.path.basename(f) if isinstance(f, str) else f["name"], formatSize(self._size(f)))
			for f in self.files])
		if self.files:
			self.fileList.SetSelection(len(self.files) - 1)

	def attach(self):
		dlg = wx.FileDialog(self, L("เลือกไฟล์ที่จะแนบ", "Choose files to attach"),
			style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE)
		if feedback.modal(dlg) != wx.ID_OK:
			return
		added = [p for p in dlg.GetPaths() if p not in self.files]
		self.files += added
		self._showFiles()
		feedback.say(L("แนบแล้ว %d ไฟล์ รวม %s", "%d files attached, total %s")
			% (len(self.files), formatSize(sum(map(self._size, self.files)))))

	def detach(self):
		i = self.fileList.GetSelection()
		if i == wx.NOT_FOUND:
			feedback.say(L("ไม่ได้เลือกไฟล์แนบ", "No attachment selected"))
			return
		del self.files[i]
		self._showFiles()
		feedback.say(L("เอาไฟล์ออกแล้ว", "Attachment removed"))

	def onFileKey(self, evt):
		if evt.GetKeyCode() == wx.WXK_DELETE:
			self.detach()
		else:
			evt.Skip()

	# ------------------------------------------------------------ sending

	def pickContact(self):
		field = self.FindFocus()
		if field not in (self.to, self.cc, self.bcc):
			field = self.to
		dlg = ContactPicker(self, self.service.contacts())
		if feedback.modal(dlg) == wx.ID_OK and dlg.chosen():
			old = field.GetValue().rstrip(" ,;")
			field.SetValue((old + ", " if old else "") + mime.formatAddress(*dlg.chosen()))
			field.SetInsertionPointEnd()
			field.SetFocus()

	def template(self):
		dlg = extras.TemplatesDialog(self, self.service.prefs, (self.subject.GetValue(), mime.splitQuoted(self.body.GetValue())[0]))
		if feedback.modal(dlg) != wx.ID_OK:
			return
		people = mime.splitAddresses(self.to.GetValue())[0]
		name = people[0][0] if people else ""
		if not self.subject.GetValue().strip():
			self.subject.SetValue(extras.expand(dlg.result["subject"], name))
		self.body.WriteText(extras.expand(dlg.result["body"], name))
		self.body.SetFocus()
		feedback.say(L("แทรกแม่แบบแล้ว", "Template inserted"))

	def warnings(self, count):
		result = []
		if not self.subject.GetValue().strip():
			result.append(L("ยังไม่ได้ใส่หัวเรื่อง", "There is no subject"))
		if not mime.splitQuoted(self.body.GetValue())[0].strip():
			result.append(L("ยังไม่ได้เขียนข้อความ", "The message is empty"))
		if not self.files and mime.mentionsAttachment(self.body.GetValue()):
			result.append(L("ข้อความพูดถึงไฟล์แนบ แต่ยังไม่ได้แนบไฟล์", "The text mentions an attachment, but nothing is attached"))
		if count >= MANY:
			result.append(L("เมลนี้จะส่งถึงผู้รับจำนวนมาก", "This message goes to many people"))
		return result

	def send(self):
		if not self.accounts:
			return
		people = {}
		for field, label in ((self.to, L("ถึง", "To")), (self.cc, L("สำเนา", "Cc")), (self.bcc, L("สำเนาลับ", "Bcc"))):
			good, bad = mime.splitAddresses(field.GetValue())
			if bad:
				field.SetFocus()
				feedback.error(L("ที่อยู่อีเมลไม่ถูกต้องในช่อง%s: %s", "Invalid address in %s: %s") % (label, ", ".join(bad)))
				return
			people[field] = good
		everyone = list(dict.fromkeys(a for f in (self.to, self.cc, self.bcc) for _n, a in people[f]))
		if not everyone:
			self.to.SetFocus()
			feedback.error(L("ยังไม่ได้ใส่ผู้รับ", "There is no recipient"))
			return
		if sum(map(self._size, self.files)) > LIMIT:
			feedback.error(L("ไฟล์แนบรวมเกิน 25 เมกะไบต์ ผู้ให้บริการส่วนใหญ่ไม่รับ", "Attachments exceed 25 megabytes, which most providers refuse"))
			return
		account = self.accounts[self.sender.GetSelection()]
		warnings = self.warnings(len(everyone))
		if warnings or conf()["confirmSend"]:
			lines = [L("ระวัง: ", "Careful: ") + w for w in warnings]
			lines.append(L("ส่งจาก %s", "From %s") % account["email"])
			for field, label in ((self.to, L("ถึง", "To")), (self.cc, L("สำเนา", "Cc")), (self.bcc, L("สำเนาลับ", "Bcc"))):
				if people[field]:
					names = [mime.formatAddress(*p) for p in people[field]]
					more = L(" และอีก %d คน", " and %d more") % (len(names) - MANY) if len(names) > MANY else ""
					lines.append("%s: %s%s" % (label, ", ".join(names[:MANY]), more))
			lines.append(L("หัวเรื่อง: %s", "Subject: %s") % (self.subject.GetValue().strip() or "-"))
			if self.files:
				lines.append(L("ไฟล์แนบ %d ไฟล์", "%d attachments") % len(self.files))
			lines.append(L("ต้องการส่งหรือไม่", "Send this message?"))
			if not feedback.ask("\n".join(lines), self):
				return
		try:
			data = self.collect()
			self.draftId = self.service.drafts.save(self.draftId, data)
			files = [f if isinstance(f, str) else (f["name"], f["type"], self.service.drafts.blob(f["blob"])) for f in self.files]
			msg = mime.build(account, people[self.to], people[self.cc], people[self.bcc], data["subject"], data["body"], files,
				data["inReplyTo"], data["references"])
			delay = conf()["sendDelay"]
			self.service.outbox.add(account["id"], msg, everyone, delay, {
				"subject": data["subject"], "to": data["to"], "draft": self.draftId, "origin": data["origin"],
				"people": [list(p) for f in (self.to, self.cc, self.bcc) for p in people[f]]})
		except OSError as e:
			feedback.error(L("อ่านไฟล์แนบหรือบันทึกไม่ได้: %s", "Cannot read an attachment or save: %s") % (e.filename or e))
			return
		feedback.notify(L("จะส่งในอีก %d วินาที กด NVDA+Windows+M แล้ว Z เพื่อยกเลิก", "Sending in %d seconds. Press NVDA+Windows+M then Z to undo")
			% delay if delay else L("กำลังส่ง", "Sending"), "start")
		self._finish()

	# ------------------------------------------------------------ closing

	def discard(self):
		if self.snapshot() != self._saved or self.draftId:
			if not feedback.ask(L("ทิ้งข้อความนี้ถาวรหรือไม่", "Discard this message permanently?"), self):
				return
		self.service.drafts.delete(self.draftId)
		self._finish()

	def _finish(self):
		self.timer.Stop()
		Composer.windows.discard(self)
		self.Destroy()

	def onClose(self, evt):
		try:
			if self.saveDraft():
				feedback.notify(L("บันทึกร่างแล้ว", "Draft saved"))
		except OSError:
			if evt.CanVeto():
				evt.Veto()
				return
		self._finish()

	def onKey(self, evt):
		code, mods = feedback.key(evt), feedback.mods(evt)
		if mods == "c" and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self.send()
		elif mods == "c" and code == ord("K"):
			self.pickContact()
		elif mods == "c" and code == ord("S"):
			try:
				self.saveDraft()
				feedback.say(L("บันทึกร่างแล้ว", "Draft saved"))
			except OSError:
				pass
		elif mods == "c" and code == ord("T"):
			self.template()
		elif mods == "cs" and code == ord("A"):
			self.attach()
		elif not mods and code == wx.WXK_ESCAPE:
			self.Close()
		else:
			evt.Skip()
