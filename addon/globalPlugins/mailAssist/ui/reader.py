# MailAssist - reading window, links and attachments
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import os
import re
import tempfile
import webbrowser

import api
import nh3
import ui
import wx
from gui import guiHelper

from .. import feedback
from ..core import invite, mime, safety
from ..core.errors import MailError
from ..core.safety import host, misleading
from ..lang import L, errorText, formatDate, formatSize
from . import extras

_TEMP_PREFIX = "MailAssist-"


def cleanTemp():
	"""Attachments opened earlier. Files still open in another program are left for next time."""
	import shutil
	base = tempfile.gettempdir()
	for name in os.listdir(base):
		if name.startswith(_TEMP_PREFIX):
			shutil.rmtree(os.path.join(base, name), ignore_errors=True)


def writeAttachment(path, data):
	with open(path, "wb") as f:
		f.write(data)
	if os.name == "nt":
		try:  # Same mark a browser adds: Office opens it in Protected View, SmartScreen checks programs
			with open(path + ":Zone.Identifier", "w") as f:
				f.write("[ZoneTransfer]\r\nZoneId=3\r\n")
		except OSError:
			pass  # FAT and network drives have no streams


def freePath(folder, name):
	stem, ext = os.path.splitext(name)
	path, n = os.path.join(folder, name), 2
	while os.path.exists(path):
		path = os.path.join(folder, "%s (%d)%s" % (stem, n, ext))
		n += 1
	return path


def openLink(text, url, parent):
	if not re.match(r"https?://", url, re.I):
		feedback.error(L("เปิดได้เฉพาะลิงก์เว็บ", "Only web links can be opened"))
		return
	if misleading(text, url) and not feedback.ask(L(
		"ระวัง: ข้อความลิงก์เขียนว่า %s แต่ปลายทางจริงคือ %s อาจเป็นเมลหลอกลวง ต้องการเปิดหรือไม่",
		"Careful: the link text says %s but it really goes to %s. This may be a scam. Open it anyway?") % (text, host(url)), parent):
		return
	webbrowser.open(url)


_TAGS = {"a", "abbr", "b", "blockquote", "br", "caption", "code", "dd", "div", "dl", "dt", "em", "h1", "h2", "h3", "h4", "h5",
	"h6", "hr", "i", "li", "ol", "p", "pre", "s", "span", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th",
	"thead", "tr", "u", "ul"}


def safeHtml(source):
	"""No pictures (they tell the sender you opened the mail), styles or scripts."""
	source = re.sub(r"<img\b[^>]*?\balt\s*=\s*(\"([^\"]*)\"|'([^']*)')[^>]*>",
		lambda m: " %s " % (m.group(2) or m.group(3) or ""), source, flags=re.I)
	return nh3.clean(source, tags=_TAGS, clean_content_tags={"script", "style", "title"},
		attributes={"a": {"href"}, "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan", "scope"}},
		url_schemes={"http", "https", "mailto"})


class ListDialog(wx.Dialog):
	"""A list with command buttons; Enter runs the first one."""

	def __init__(self, parent, title, label, rows, commands):
		super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.list = helper.addLabeledControl(label, wx.ListBox, choices=rows, size=(560, 240))
		if rows:
			self.list.SetSelection(0)
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		for text, fn in commands:
			b = buttons.addButton(self, label=text)
			b.Bind(wx.EVT_BUTTON, lambda e, fn=fn: self._run(fn))
		buttons.addButton(self, id=wx.ID_CANCEL, label=L("ปิด", "Close"))
		helper.addItem(buttons)
		if commands:
			self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self._run(commands[0][1]))
			self._first = commands[0][1]
			self.list.Bind(wx.EVT_KEY_DOWN, self._onKey)
		self.SetEscapeId(wx.ID_CANCEL)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.list.SetFocus()

	def _onKey(self, evt):
		if evt.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self._run(self._first)
		else:
			evt.Skip()

	def _run(self, fn):
		index = self.list.GetSelection()
		if index != wx.NOT_FOUND:
			fn(self, index)


def showLinks(parent, message):
	links = message.links
	if not links:
		feedback.say(L("ไม่มีลิงก์ในเมลนี้", "No links in this message"))
		return

	def copy(dlg, i):
		api.copyToClip(links[i][1])
		feedback.say(L("คัดลอกลิงก์แล้ว", "Link copied"))
	rows = ["%s, %s" % (t[:120], host(u) or u) if t != u else u for t, u in links]
	feedback.modal(ListDialog(parent, L("ลิงก์ในเมล", "Links"), L("ลิงก์:", "Links:"), rows, [
		(L("เ&ปิด", "&Open"), lambda dlg, i: openLink(*links[i], dlg)),
		(L("&คัดลอก", "&Copy"), copy)]))


def _trust(att, parent, opening):
	if not att.dangerous:
		return True
	if opening:
		feedback.alert(L(
			"ไฟล์ %s เป็นชนิดที่สั่งงานคอมพิวเตอร์ได้และอาจเป็นอันตราย MailAssist จึงไม่เปิดให้โดยตรง ถ้ามั่นใจในผู้ส่งให้บันทึกก่อนแล้วเปิดเอง",
			"%s is a type of file that can control the computer and may be harmful, so MailAssist does not open it. If you trust the sender, save it and open it yourself")
			% att.name, parent)
		return False
	return feedback.ask(L("ไฟล์ %s อาจเป็นอันตราย ต้องการบันทึกหรือไม่", "%s may be harmful. Save it anyway?") % att.name, parent)


def showAttachments(parent, message):
	files = message.attachments
	if not files:
		feedback.say(L("ไม่มีไฟล์แนบ", "No attachments"))
		return

	def failed(e):
		feedback.error(L("บันทึกไม่ได้: %s", "Cannot save: %s") % (e.strerror or e))

	def openFile(dlg, i):
		if not _trust(files[i], dlg, True):
			return
		try:
			path = os.path.join(tempfile.mkdtemp(prefix=_TEMP_PREFIX), files[i].name)
			writeAttachment(path, files[i].data)
			os.startfile(path)
		except OSError as e:
			failed(e)

	def save(dlg, i):
		if not _trust(files[i], dlg, False):
			return
		picker = wx.FileDialog(dlg, L("บันทึกไฟล์แนบ", "Save attachment"), defaultFile=files[i].name,
			style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
		if feedback.modal(picker) == wx.ID_OK:
			try:
				writeAttachment(picker.GetPath(), files[i].data)
				feedback.notify(L("บันทึกแล้ว", "Saved"))
			except OSError as e:
				failed(e)

	def saveAll(dlg, _i):
		chosen = [f for f in files if _trust(f, dlg, False)]
		if not chosen:
			return
		picker = wx.DirDialog(dlg, L("เลือกโฟลเดอร์ที่จะบันทึก", "Choose a folder"))
		if feedback.modal(picker) == wx.ID_OK:
			try:
				for f in chosen:
					writeAttachment(freePath(picker.GetPath(), f.name), f.data)
				feedback.notify(L("บันทึก %d ไฟล์แล้ว", "%d files saved") % len(chosen))
			except OSError as e:
				failed(e)
	rows = ["%s, %s" % (f.name, formatSize(f.size)) for f in files]
	feedback.modal(ListDialog(parent, L("ไฟล์แนบ", "Attachments"), L("ไฟล์แนบ:", "Attachments:"), rows, [
		(L("เ&ปิด", "&Open"), openFile), (L("&บันทึก...", "&Save..."), save), (L("บันทึก&ทั้งหมด...", "Save &all..."), saveAll)]))


def people(items):
	return ", ".join(mime.formatAddress(n, a) for n, a in items)


def headerText(m):
	lines = [
		L("เรื่อง: ", "Subject: ") + (m.subject or L("ไม่มีหัวเรื่อง", "no subject")),
		L("จาก: ", "From: ") + mime.formatAddress(*m.sender),
		L("ถึง: ", "To: ") + people(m.to),
	]
	if m.cc:
		lines.append(L("สำเนา: ", "Cc: ") + people(m.cc))
	if m.replyTo and m.replyTo[0][1].lower() != m.sender[1].lower():
		lines.append(L("ตอบกลับไปที่: ", "Reply to: ") + people(m.replyTo))
	lines.append(L("วันที่: ", "Date: ") + formatDate(m.date, True))
	if m.attachments:
		lines.append(L("ไฟล์แนบ %d ไฟล์: ", "%d attachments: ") % len(m.attachments) + ", ".join(f.name for f in m.attachments))
	return "\n".join(lines)


class Reader(wx.Dialog):
	def __init__(self, mailbox, entry, message):
		super().__init__(mailbox, title="MailAssist", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MAXIMIZE_BOX)
		self.mailbox = mailbox
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.text = helper.addLabeledControl(L("ข้อความ:", "Message:"), wx.TextCtrl,
			style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, size=(760, 460))
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		self.commands = {
			("c", ord("R")): lambda: mailbox.reply(self.entry, self.message, False),
			("cs", ord("R")): lambda: mailbox.reply(self.entry, self.message, True),
			("c", ord("F")): lambda: mailbox.forward(self.entry, self.message),
			("c", ord("L")): lambda: showLinks(self, self.message),
			("c", ord("T")): lambda: showAttachments(self, self.message),
			("c", ord("H")): self.showHtml,
			("c", ord("Q")): self.toggleQuoted,
			("c", ord("D")): self.delete,
			("c", ord("G")): lambda: mailbox.toggleFlag([self.entry]),
			("c", ord("I")): lambda: extras.answerInvite(self, mailbox.plugin, self.account(), self.invite),
			("cs", ord("U")): lambda: extras.unsubscribe(self, mailbox.plugin, self.account(), self.message, bool(self.warnings)),
			("cs", ord("L")): lambda: mailbox.editLabels([self.entry]),
			("cs", ord("P")): lambda: mailbox.toggleVip([self.entry]),
			("c", wx.WXK_PAGEDOWN): lambda: self.step(1),
			("c", wx.WXK_PAGEUP): lambda: self.step(-1),
			("", wx.WXK_ESCAPE): self.Close,
		}
		self.attachButton = None
		for label, cmd in (
			(L("&ตอบกลับ", "&Reply"), ("c", ord("R"))), (L("ตอบทั้ง&หมด", "Reply &all"), ("cs", ord("R"))),
			(L("&ส่งต่อ", "&Forward"), ("c", ord("F"))), (L("ไฟล์แ&นบ", "A&ttachments"), ("c", ord("T"))),
			(L("&ลิงก์", "&Links"), ("c", ord("L"))), (L("มุมมอง &HTML", "&HTML view"), ("c", ord("H"))),
			(L("ล&บ", "&Delete"), ("c", ord("D"))), (L("&ปิด", "&Close"), ("", wx.WXK_ESCAPE))):
			b = buttons.addButton(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda e, cmd=cmd: self.commands[cmd]())
			if cmd == ("c", ord("T")):
				self.attachButton = b
		helper.addItem(buttons)
		self.Bind(wx.EVT_CHAR_HOOK, self.onKey)
		self.Bind(wx.EVT_CLOSE, self.onClose)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.load(entry, message)
		self.text.SetFocus()

	def load(self, entry, message):
		self.entry, self.message = entry, message
		self.new, self.quoted = mime.splitQuoted(message.text)
		self.showQuoted = not self.quoted
		self.invite = None
		if message.calendar:
			try:
				self.invite = invite.parse(message.calendar)
			except Exception:
				pass  # a broken invitation must not hide the message
		self.warnings = safety.check(message, self.mailbox.service.known())
		if self.warnings:
			feedback.play("error")
		self.SetTitle("%s - MailAssist" % (message.subject or L("ไม่มีหัวเรื่อง", "no subject")))
		self.attachButton.SetLabel(L("ไฟล์แ&นบ (%d)", "A&ttachments (%d)") % len(message.attachments))
		self.attachButton.Enable(bool(message.attachments))
		self._fill()

	def _fill(self):
		body = self.message.text if self.showQuoted else self.new + "\n\n" + L(
			"[ซ่อนข้อความเดิมไว้ กด Ctrl+Q เพื่อแสดง]", "[Earlier messages are hidden. Press Ctrl+Q to show them]")
		top = [L("ระวัง: ", "Careful: ") + extras.warningText(*w) for w in self.warnings] + [headerText(self.message)]
		if self.invite:
			top.append(extras.inviteText(self.invite))
		self.text.SetValue("\n".join(top) + "\n\n" + (body or L("[ไม่มีข้อความ]", "[empty message]")))
		self.text.SetInsertionPoint(0)

	def account(self):
		return self.mailbox._workerOf(self.entry).id

	def toggleQuoted(self):
		if not self.quoted:
			feedback.say(L("เมลนี้ไม่มีข้อความเดิม", "No earlier messages in this mail"))
			return
		position = self.text.GetInsertionPoint()
		self.showQuoted = not self.showQuoted
		self._fill()
		self.text.SetInsertionPoint(min(position, self.text.GetLastPosition()))
		feedback.say(L("แสดงข้อความเดิม", "Earlier messages shown") if self.showQuoted else L("ซ่อนข้อความเดิม", "Earlier messages hidden"))

	def showHtml(self):
		if not self.message.html:
			feedback.say(L("เมลนี้เป็นข้อความธรรมดา", "This message is plain text"))
			return
		ui.browseableMessage(safeHtml(self.message.html), self.message.subject or "MailAssist", isHtml=True,
			closeButton=True, copyButton=True, sanitizeHtmlFunc=lambda text: text)

	def step(self, offset):
		entry = self.mailbox.neighbour(self.entry, offset)
		if entry is None:
			feedback.play("empty")
			feedback.say(L("ไม่มีเมลถัดไป", "No next message") if offset > 0 else L("ไม่มีเมลก่อนหน้า", "No previous message"))
			return

		def ready(message):
			if self:
				self.load(entry, message)
				self.text.SetFocus()
				feedback.say("%s, %s" % (message.subject or L("ไม่มีหัวเรื่อง", "no subject"), message.sender[0] or message.sender[1]))
		self.mailbox.fetch(entry, ready)

	def delete(self):
		self.mailbox.moveTo([self.entry], role="trash", then=lambda: self and self.Close())

	def onKey(self, evt):
		fn = self.commands.get((feedback.mods(evt), feedback.key(evt)))
		if fn:
			fn()
		else:
			evt.Skip()

	def onClose(self, evt):
		self.mailbox.readers.discard(self)
		self.Destroy()
		if self.mailbox:
			self.mailbox.Raise()
			self.mailbox.list.SetFocus()


def reportError(e):
	feedback.error(errorText(e if isinstance(e, MailError) else MailError("unexpected", str(e))))
