# MailAssist - templates, labels, automatic replies, rules, invitations and unsubscribing
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import datetime
import threading
import webbrowser

import wx
import wx.adv
from gui import guiHelper
from gui.nvdaControls import CustomCheckListBox

from .. import feedback
from ..core import invite, mime, safety, server
from ..core.errors import MailError
from ..lang import L, conf, errorText, folderLabel, formatDate


def background(fn, done):
	"""Run fn in a thread; done(result, error) in the UI thread."""
	def run():
		try:
			result, error = fn(), None
		except MailError as e:
			result, error = None, e
		except Exception as e:
			result, error = None, MailError("unexpected", "%s: %s" % (type(e).__name__, e))
		wx.CallAfter(done, result, error)
	threading.Thread(target=run, name="MailAssistExtra", daemon=True).start()


def warningText(code, a, b):
	return {
		"name_address": L("ชื่อผู้ส่งแสดงอีเมล %s แต่ส่งจาก %s", "The sender's name shows %s, but it was sent from %s"),
		"auth": L("ผู้ให้บริการของคุณยืนยันไม่ได้ว่าเมลมาจาก %s จริง%s", "Your provider could not confirm that this really came from %s%s"),
		"impostor": L("ชื่อเหมือนคนที่คุณเคยเขียนถึง (%s) แต่คนนั้นใช้อีเมล %s", "Same name as someone you have written to (%s), who uses %s"),
		"reply": L("ถ้าตอบ เมลจะไปที่อีเมลฟรี %s ไม่ใช่ %s", "A reply would go to the free address %s, not to %s"),
		"link": L("ลิงก์เขียนว่า %s แต่ไปที่ %s", "A link says %s but goes to %s"),
		"ip": L("มีลิงก์ไปยังหมายเลขเครื่อง %s แทนชื่อเว็บ%s", "A link goes to the number %s instead of a web name%s"),
		"idn": L("มีลิงก์ที่ใช้ตัวอักษรคล้ายกัน: %s ชื่อจริงคือ %s", "A link uses look-alike letters: %s, really %s"),
		"file": L("ไฟล์แนบ %s เป็นชนิดที่อาจเป็นอันตราย%s", "The attachment %s is of a type that can be harmful%s"),
	}[code] % (a, b)


# ---------------------------------------------------------------- invitations

def inviteText(inv):
	end = inv.end
	if inv.allDay:
		def day(stamp):
			return formatDate(stamp, True).rpartition(" ")[0]
		when = day(inv.start)
		if end and end - inv.start > 90000:
			when += L(" ถึง ", " to ") + day(end - 43200)
		when += L(" ทั้งวัน", ", all day")
	else:
		when = formatDate(inv.start, True)
		if end:
			same = datetime.date.fromtimestamp(end) == datetime.date.fromtimestamp(inv.start)
			when += L(" ถึง ", " to ") + (formatDate(end, True).rpartition(" ")[2] if same else formatDate(end, True))
		if inv.zone:
			when += L(" ตามเวลาของ %s ซึ่งแปลงเป็นเวลาเครื่องนี้ไม่ได้", " in the time zone %s, which could not be converted") % inv.zone
	lines = [(L("นัดหมายถูกยกเลิก: ", "Meeting cancelled: ") if inv.cancelled else L("นัดหมาย: ", "Meeting: ")) + (inv.summary or "-"),
		L("เวลา: ", "When: ") + when]
	if inv.repeats:
		lines.append(L("เป็นนัดที่เกิดซ้ำ", "This meeting repeats"))
	if inv.location:
		lines.append(L("สถานที่: ", "Where: ") + inv.location.replace("\n", ", "))
	if inv.organizer[1]:
		lines.append(L("ผู้จัด: ", "Organizer: ") + mime.formatAddress(*inv.organizer))
	if inv.canReply:
		lines.append(L("กด Ctrl+I เพื่อตอบรับหรือปฏิเสธ", "Press Ctrl+I to accept or decline"))
	return "\n".join(lines)


def answerInvite(parent, plugin, accountId, inv):
	if inv is None or not inv.canReply:
		feedback.say(L("เมลนี้ไม่มีคำเชิญที่ตอบได้", "This message has no invitation to answer"))
		return
	names = [L("ตอบรับ", "Accept"), L("ตอบรับแบบไม่แน่นอน", "Tentative"), L("ปฏิเสธ", "Decline")]
	dlg = wx.SingleChoiceDialog(parent, inviteText(inv).rpartition("\n")[0] + "\n\n" + L("คำตอบ:", "Your answer:"),
		L("ตอบคำเชิญ", "Answer the invitation"), names)
	if feedback.modal(dlg) != wx.ID_OK:
		return
	answer = ("ACCEPTED", "TENTATIVE", "DECLINED")[dlg.GetSelection()]
	account = plugin.service.store.get(accountId)
	msg = invite.reply(inv, account, answer)
	queue(plugin, account, msg, [inv.organizer[1]])


def queue(plugin, account, msg, recipients):
	"""Send a message MailAssist wrote itself, with the usual time to change one's mind."""
	delay = conf()["sendDelay"]
	plugin.service.outbox.add(account["id"], msg, recipients, delay, {"subject": str(msg["Subject"]), "to": ", ".join(recipients)})
	feedback.notify(L("จะส่งในอีก %d วินาที กด NVDA+Windows+M แล้ว Z เพื่อยกเลิก", "Sending in %d seconds. Press NVDA+Windows+M then Z to undo") % delay
		if delay else L("กำลังส่ง", "Sending"), "start")


# ---------------------------------------------------------------- unsubscribing

def unsubscribe(parent, plugin, accountId, message, suspicious):
	way = safety.unsubscribe(message)
	if not way:
		feedback.say(L("ผู้ส่งไม่ได้ให้วิธีเลิกรับไว้ ลองหาลิงก์ท้ายเมลด้วย Ctrl+L", "The sender gives no way to unsubscribe. Look for a link at the end with Ctrl+L"))
		return
	sender = mime.formatAddress(*message.sender)
	text = ""
	if suspicious:
		text = L("ระวัง: เมลนี้มีจุดน่าสงสัย การเลิกรับจะบอกผู้ส่งว่าอีเมลนี้มีคนใช้อยู่ ย้ายไปสแปมอาจดีกว่า\n",
			"Careful: this message looks suspicious. Unsubscribing tells the sender that your address is in use; moving it to Spam may be better.\n")
	if way[0] == "web":
		text += L("เลิกรับเมลจาก %s ต้องทำต่อในหน้าเว็บ %s เปิดหรือไม่", "To unsubscribe from %s you must finish on the web page %s. Open it?") % (sender, safety.host(way[1]))
	else:
		text += L("เลิกรับเมลจาก %s หรือไม่", "Unsubscribe from %s?") % sender
	if not feedback.ask(text, parent):
		return
	if way[0] == "web":
		webbrowser.open(way[1])
	elif way[0] == "mail":
		account = plugin.service.store.get(accountId)
		queue(plugin, account, mime.build(account, [("", way[1])], [], [], way[2], way[2]), [way[1]])
	else:
		def done(_result, error):
			if error:
				feedback.error(L("เลิกรับไม่สำเร็จ: %s", "Could not unsubscribe: %s") % errorText(error))
			else:
				feedback.notify(L("ส่งคำขอเลิกรับแล้ว อาจยังได้รับเมลอีกสองสามวัน", "Unsubscribe request sent. Mail may still arrive for a few days"))
		background(lambda: safety.postUnsubscribe(way[1]), done)


# ---------------------------------------------------------------- templates

def expand(text, name):
	now = datetime.datetime.now()
	today = formatDate(now.timestamp(), True).rpartition(" ")[0]
	for key, value in (("{ชื่อ}", name), ("{name}", name), ("{วันที่}", today), ("{date}", today)):
		text = text.replace(key, value)
	return text


class TemplatesDialog(wx.Dialog):
	"""EndModal(ID_OK) leaves the chosen template in .result"""

	def __init__(self, parent, prefs, current=None):
		super().__init__(parent, title=L("แม่แบบข้อความ", "Message templates"))
		self.prefs, self.current, self.result = prefs, current, None
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.list = helper.addLabeledControl(L("&แม่แบบ:", "&Templates:"), wx.ListBox, size=(420, 200))
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		for label, fn in ((L("แ&ทรกในข้อความ", "&Insert"), self.insert),
			(L("&บันทึกข้อความปัจจุบันเป็นแม่แบบ...", "&Save the current message as a template..."), self.save), (L("&ลบ", "&Delete"), self.delete)):
			b = buttons.addButton(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda e, fn=fn: fn())
		buttons.addButton(self, id=wx.ID_CANCEL, label=L("ปิด", "Close"))
		helper.addItem(buttons)
		self.list.Bind(wx.EVT_KEY_DOWN, self.onKey)
		self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.insert())
		self.SetEscapeId(wx.ID_CANCEL)
		self.fill()
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.list.SetFocus()

	def fill(self):
		self.list.Set([t["name"] for t in self.prefs.templates] or [L("ยังไม่มีแม่แบบ", "No templates yet")])
		self.list.SetSelection(0)

	def onKey(self, evt):
		if evt.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self.insert()
		elif evt.GetKeyCode() == wx.WXK_DELETE:
			self.delete()
		else:
			evt.Skip()

	def _chosen(self):
		i = self.list.GetSelection()
		return self.prefs.templates[i] if 0 <= i < len(self.prefs.templates) else None

	def insert(self):
		self.result = self._chosen()
		if self.result:
			self.EndModal(wx.ID_OK)

	def save(self):
		subject, body = self.current
		if not body.strip():
			feedback.error(L("ยังไม่ได้เขียนข้อความ", "The message is empty"))
			return
		dlg = wx.TextEntryDialog(self, L("ชื่อแม่แบบ ในข้อความใช้ {ชื่อ} และ {วันที่} แทนชื่อผู้รับและวันที่ได้",
			"Template name. In the text, {name} and {date} stand for the recipient's name and today's date"), L("บันทึกแม่แบบ", "Save template"), subject)
		if feedback.modal(dlg) == wx.ID_OK and dlg.GetValue().strip():
			self.prefs.putTemplate(dlg.GetValue().strip(), subject, body)
			self.fill()
			feedback.notify(L("บันทึกแม่แบบแล้ว", "Template saved"))

	def delete(self):
		t = self._chosen()
		if t and feedback.ask(L("ลบแม่แบบ %s หรือไม่", "Delete the template %s?") % t["name"], self):
			self.prefs.deleteTemplate(t["name"])
			self.fill()


# ---------------------------------------------------------------- labels

class LabelsDialog(wx.Dialog):
	def __init__(self, parent, names, mine, graph):
		super().__init__(parent, title=L("หมวดหมู่", "Categories") if graph else L("ป้ายกำกับ", "Labels"))
		self.names, self.before = names, set(mine)
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.list = helper.addLabeledControl(L("กดเว้นวรรคเพื่อเลือก:", "Press Space to check:"), CustomCheckListBox, choices=names, size=(380, 260))
		for i, name in enumerate(names):
			self.list.Check(i, name in self.before)
		if names:
			self.list.SetSelection(0)
		self.new = helper.addLabeledControl(L("เพิ่มชื่อใหม่ (ไม่บังคับ):", "Add a new one (optional):"), wx.TextCtrl, size=(380, -1))
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.list.SetFocus()

	def changes(self):
		now = {n for i, n in enumerate(self.names) if self.list.IsChecked(i)}
		new = " ".join(self.new.GetValue().split())
		if new:
			now.add(new)
		return sorted(now - self.before), sorted(self.before - now)


# ---------------------------------------------------------------- automatic reply

class AutoReplyDialog(wx.Dialog):
	def __init__(self, parent, account, api, current):
		super().__init__(parent, title=L("ตอบกลับอัตโนมัติ: %s", "Automatic reply: %s") % account["email"])
		self.api, self.old, self.busy = api, current, False
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.on = helper.addItem(wx.CheckBox(self, label=L("เ&ปิดการตอบกลับอัตโนมัติ", "&Turn on automatic replies")))
		self.on.SetValue(current["on"])
		self.subject = None
		if current["subject"] is not None:
			self.subject = helper.addLabeledControl(L("&หัวเรื่อง:", "&Subject:"), wx.TextCtrl, size=(460, -1))
			self.subject.SetValue(current["subject"])
		self.text = helper.addLabeledControl(L("&ข้อความ:", "&Message:"), wx.TextCtrl, style=wx.TE_MULTILINE, size=(460, 160))
		self.text.SetValue(current["text"])
		self.period = helper.addItem(wx.CheckBox(self, label=L("กำหนด&ช่วงวันที่", "Only between these &dates")))
		self.period.SetValue(bool(current["start"] and current["end"]))
		self.dates = []
		for label, stamp in ((L("วันแรก:", "First day:"), current["start"]), (L("วันสุดท้าย:", "Last day:"), current["end"])):
			# NVDA's helper does not know date controls: the text just before one becomes its name
			row = wx.BoxSizer(wx.HORIZONTAL)
			row.Add(wx.StaticText(self, label=label), flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=8)
			d = wx.adv.DatePickerCtrl(self, style=wx.adv.DP_DROPDOWN)
			d.SetName(label)
			row.Add(d)
			helper.addItem(row)
			day = datetime.date.fromtimestamp(stamp) if stamp else datetime.date.today()
			d.SetValue(wx.DateTime.FromDMY(day.day, day.month - 1, day.year))
			self.dates.append(d)
		self.contacts = helper.addItem(wx.CheckBox(self, label=L("ตอบเฉพาะคนใน&รายชื่อผู้ติดต่อ", "Reply only to people in my &contacts")))
		self.contacts.SetValue(current["contacts"])
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.Bind(wx.EVT_BUTTON, lambda e: self.save(), id=wx.ID_OK)
		self.period.Bind(wx.EVT_CHECKBOX, lambda e: self.update())
		self.update()
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.on.SetFocus()

	def update(self):
		for d in self.dates:
			d.Enable(self.period.GetValue())

	def save(self):
		if self.busy:
			return
		text = self.text.GetValue().strip()
		if self.on.GetValue() and not text:
			self.text.SetFocus()
			feedback.error(L("ยังไม่ได้เขียนข้อความ", "The message is empty"))
			return
		start = end = 0
		if self.period.GetValue():
			a, b = ((d.GetValue().GetYear(), d.GetValue().GetMonth() + 1, d.GetValue().GetDay()) for d in self.dates)
			start, end = server.dayStart(*a), server.dayEnd(*b)
			if end <= start:
				self.dates[1].SetFocus()
				feedback.error(L("วันสุดท้ายต้องไม่มาก่อนวันแรก", "The last day cannot be before the first day"))
				return
		new = {"on": self.on.GetValue(), "subject": self.subject.GetValue().strip() if self.subject else "", "text": text,
			"start": start, "end": end, "contacts": self.contacts.GetValue()}
		self.busy = True

		def done(_result, error):
			if not self:
				return
			self.busy = False
			if error:
				feedback.error(errorText(error))
				return
			feedback.notify(L("เปิดตอบกลับอัตโนมัติแล้ว", "Automatic replies are on") if new["on"] else L("ปิดตอบกลับอัตโนมัติแล้ว", "Automatic replies are off"))
			self.EndModal(wx.ID_OK)
		background(lambda: self.api.setReply(new), done)


# ---------------------------------------------------------------- rules

def ruleText(rule, folders):
	when = rule["when"]
	parts = [when["name"]] if when.get("name") else []
	if when.get("from"):
		parts.append(L("จาก %s", "from %s") % when["from"])
	for key, value in when.items():
		if key not in ("from", "name"):
			parts.append("%s %s" % (key, value))
	if rule["folder"]:
		name = next((folderLabel(f) for f in folders if f["raw"] == rule["folder"]), rule["folder"])
		parts.append(L("ไปที่ %s", "goes to %s") % name)
	if rule["archive"] and not rule["folder"]:
		parts.append(L("ข้ามกล่องจดหมาย", "skips the inbox"))
	if rule["read"]:
		parts.append(L("ทำเครื่องหมายว่าอ่านแล้ว", "marked as read"))
	return ", ".join(parts)


class RulesDialog(wx.Dialog):
	def __init__(self, parent, account, api, rules, folders):
		super().__init__(parent, title=L("กฎและตัวกรอง: %s", "Rules and filters: %s") % account["email"])
		self.api, self.rules, self.folders, self.busy = api, rules, folders, False
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.list = helper.addLabeledControl(L("&กฎ:", "&Rules:"), wx.ListBox, size=(620, 240))
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		b = buttons.addButton(self, label=L("&ลบกฎ", "&Delete rule"))
		b.Bind(wx.EVT_BUTTON, lambda e: self.delete())
		buttons.addButton(self, id=wx.ID_CANCEL, label=L("ปิด", "Close"))
		helper.addItem(buttons)
		self.SetEscapeId(wx.ID_CANCEL)
		self.fill()
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.list.SetFocus()

	def fill(self):
		self.list.Set([ruleText(r, self.folders) for r in self.rules]
			or [L("ยังไม่มีกฎ สร้างได้จากเมนูของเมลที่ต้องการ", "No rules yet. Create one from a message's menu")])
		self.list.SetSelection(0)

	def delete(self):
		i = self.list.GetSelection()
		if self.busy or not 0 <= i < len(self.rules):
			return
		rule = self.rules[i]
		if not feedback.ask(L("ลบกฎนี้ถาวรหรือไม่\n%s", "Delete this rule permanently?\n%s") % ruleText(rule, self.folders), self):
			return
		self.busy = True

		def done(_result, error):
			if not self:
				return
			self.busy = False
			if error:
				feedback.error(errorText(error))
				return
			self.rules.remove(rule)
			self.fill()
			feedback.notify(L("ลบกฎแล้ว", "Rule deleted"))
		background(lambda: self.api.deleteRule(rule["id"]), done)


class NewRuleDialog(wx.Dialog):
	def __init__(self, parent, sender, folders):
		super().__init__(parent, title=L("สร้างกฎจากผู้ส่ง", "New rule for this sender"))
		self.folders = folders
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.sender = helper.addLabeledControl(L("เมลใหม่&จาก:", "New mail &from:"), wx.TextCtrl, size=(400, -1))
		self.sender.SetValue(sender)
		self.folder = helper.addLabeledControl(L("&ย้ายไปที่:", "&Move to:"), wx.Choice,
			choices=[L("ไม่ย้าย", "Do not move")] + [folderLabel(f) for f in folders])
		self.folder.SetSelection(0)
		self.read = helper.addItem(wx.CheckBox(self, label=L("ทำเครื่องหมายว่า&อ่านแล้ว", "Mark as &read")))
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.Bind(wx.EVT_BUTTON, lambda e: self.accept(), id=wx.ID_OK)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.folder.SetFocus()

	def accept(self):
		good, bad = mime.splitAddresses(self.sender.GetValue())
		if len(good) != 1 or bad:
			self.sender.SetFocus()
			feedback.error(L("ที่อยู่อีเมลไม่ถูกต้อง", "The address is not valid"))
			return
		i = self.folder.GetSelection()
		self.result = (good[0][1], self.folders[i - 1] if i else None, self.read.GetValue())
		if not i and not self.read.GetValue():
			feedback.error(L("เลือกโฟลเดอร์หรือทำเครื่องหมายว่าอ่านแล้วอย่างน้อยหนึ่งอย่าง", "Choose a folder or mark as read"))
			return
		self.EndModal(wx.ID_OK)


def _api(plugin, account):
	if not server.available(account):
		feedback.alert(L("ความสามารถนี้ต้องลงชื่อเข้าใช้แบบ Google หรือ Microsoft บัญชีที่ใช้รหัสผ่านทำไม่ได้ ถ้าเป็น Gmail ให้แก้ไขบัญชีแล้วเลือกวิธีลงชื่อเข้าใช้ด้วย Client ID",
			"This needs a Google or Microsoft sign-in and does not work with a password. For Gmail, edit the account and choose sign-in with a Client ID"))
		return None
	return server.open_(account, plugin.service.token(account))


def _load(plugin, account, what, show):
	api = _api(plugin, account)
	if not api:
		return
	busy = feedback.Busy(L("กำลังโหลด", "Loading"))

	def done(result, error):
		busy.done()
		if error:
			feedback.error(errorText(error))
		elif plugin.service:
			show(api, result)
	background(lambda: what(api), done)


def autoReply(parent, plugin, account):
	_load(plugin, account, lambda api: api.getReply(), lambda api, r: parent and feedback.modal(AutoReplyDialog(parent, account, api, r)))


def rules(parent, plugin, account, folders):
	_load(plugin, account, lambda api: api.rules(), lambda api, r: parent and feedback.modal(RulesDialog(parent, account, api, r, folders)))


def newRule(parent, plugin, account, sender, folders):
	api = _api(plugin, account)
	if not api:
		return
	folders = [f for f in folders if f["role"] in ("", "archive", "trash")]
	dlg = NewRuleDialog(parent, sender, sorted(folders, key=lambda f: folderLabel(f).lower()))
	if feedback.modal(dlg) != wx.ID_OK:
		return

	def done(_result, error):
		if error:
			feedback.error(errorText(error))
		else:
			feedback.notify(L("สร้างกฎแล้ว มีผลกับเมลที่เข้ามาใหม่", "Rule created. It applies to mail that arrives from now on"))
	background(lambda: api.addRule(*dlg.result), done)
