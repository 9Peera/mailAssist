# MailAssist - NVDA settings panel
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import wx
from gui import guiHelper
from gui.settingsDialogs import SettingsPanel

from ..lang import L, conf

LANGS = ("auto", "th", "en")
FEEDBACK = ("both", "speech", "earcon")
ORDER = ("sender", "subject", "date")
DAYS = (0, 7, 30, 90, 365)
DELAYS = (0, 5, 10, 20, 30, 60)
NEWMAIL = ("speech", "sound", "vip", "off")
MINUTES = (1, 3, 5, 10, 15, 30, 60)


class MailAssistPanel(SettingsPanel):
	title = "MailAssist"
	plugin = None

	def _choice(self, helper, label, names, values, current):
		c = helper.addLabeledControl(label, wx.Choice, choices=names)
		c.SetSelection(values.index(current) if current in values else 0)
		return c

	def makeSettings(self, sizer):
		h = guiHelper.BoxSizerHelper(self, sizer=sizer)
		c = conf()
		self.lang = self._choice(h, L("ภาษาของ MailAssist:", "MailAssist language:"),
			[L("ตามภาษาของ NVDA", "Same as NVDA"), "ไทย (Thai)", "English"], LANGS, c["speechLanguage"])
		self.feedback = self._choice(h, L("การแจ้งสถานะ:", "Status feedback:"),
			[L("เสียงพูดและเสียงสัญญาณ", "Speech and earcons"), L("เสียงพูดอย่างเดียว", "Speech only"), L("เสียงสัญญาณอย่างเดียว", "Earcons only")],
			FEEDBACK, c["feedback"])
		self.order = self._choice(h, L("ในรายการเมลให้อ่านสิ่งนี้ก่อน:", "In the message list, read this first:"),
			[L("ผู้ส่ง", "Sender"), L("หัวเรื่อง", "Subject"), L("วันที่", "Date")], ORDER, c["listOrder"])
		self.days = self._choice(h, L("เก็บเมลในกล่องจดหมายไว้อ่านออฟไลน์:", "Keep inbox mail for offline reading:"),
			[L("ไม่เก็บลงเครื่อง", "Keep nothing on this computer")] + [L("%d วันล่าสุด", "Last %d days") % d for d in DAYS[1:]], DAYS, c["offlineDays"])
		self.delay = self._choice(h, L("หน่วงเวลาส่งเพื่อให้ยกเลิกได้:", "Delay sending so that it can be undone:"),
			[L("ไม่หน่วง", "No delay")] + [L("%d วินาที", "%d seconds") % d for d in DELAYS[1:]], DELAYS, c["sendDelay"])
		self.newMail = self._choice(h, L("เมื่อมีเมลใหม่:", "When new mail arrives:"),
			[L("เสียงสัญญาณและอ่านผู้ส่งกับหัวเรื่อง", "Sound, then speak the sender and subject"), L("เสียงสัญญาณอย่างเดียว", "Sound only"),
				L("แจ้งและอ่านเฉพาะคนสำคัญ", "Alert and speak only for important people"),
				L("ไม่แจ้ง", "Do nothing")], NEWMAIL, c["newMail"])
		self.minutes = self._choice(h, L("ตรวจเมลใหม่อัตโนมัติ:", "Check for new mail automatically:"),
			[L("ทุก %d นาที", "Every %d minutes") % m for m in MINUTES], MINUTES, c["checkMinutes"])
		self.quiet = h.addItem(wx.CheckBox(self, label=L("ไม่แจ้งเมลใหม่ในช่วงเวลาพัก", "No new mail alerts during quiet hours")))
		self.quiet.SetValue(c["quiet"])
		hours = ["%d:00" % n for n in range(24)]
		self.quietFrom = self._choice(h, L("เริ่มพัก:", "Quiet from:"), hours, range(24), c["quietFrom"])
		self.quietTo = self._choice(h, L("เลิกพัก:", "Quiet until:"), hours, range(24), c["quietTo"])
		self.boxes = {}
		for key, label in (
			("confirmSend", L("อ่านผู้รับและถามยืนยันก่อนส่งทุกครั้ง", "Read the recipients and ask before every send")),
			("confirmDelete", L("ถามก่อนย้ายไปถังขยะ", "Ask before moving to Trash")),
			("buddhistYear", L("ใช้ปี พ.ศ. เมื่อพูดภาษาไทย", "Use Buddhist Era years in Thai"))):
			self.boxes[key] = h.addItem(wx.CheckBox(self, label=label))
			self.boxes[key].SetValue(c[key])
		b = h.addItem(wx.Button(self, label=L("จัดการ&บัญชีอีเมล...", "Manage e-mail &accounts...")))
		b.Bind(wx.EVT_BUTTON, lambda e: self.plugin and self.plugin.showAccounts())
		b = h.addItem(wx.Button(self, label=L("คัดลอกข้อมูล&วินิจฉัย", "Copy &diagnostics")))
		b.Bind(wx.EVT_BUTTON, lambda e: self.plugin and self.plugin.copyDiagnostics())

	def onSave(self):
		c = conf()
		c["speechLanguage"] = LANGS[self.lang.GetSelection()]
		c["feedback"] = FEEDBACK[self.feedback.GetSelection()]
		c["listOrder"] = ORDER[self.order.GetSelection()]
		c["offlineDays"] = DAYS[self.days.GetSelection()]
		c["sendDelay"] = DELAYS[self.delay.GetSelection()]
		c["newMail"] = NEWMAIL[self.newMail.GetSelection()]
		c["checkMinutes"] = MINUTES[self.minutes.GetSelection()]
		c["quiet"] = self.quiet.GetValue()
		c["quietFrom"], c["quietTo"] = self.quietFrom.GetSelection(), self.quietTo.GetSelection()
		for key, box in self.boxes.items():
			c[key] = box.GetValue()
		if self.plugin and self.plugin.service:
			self.plugin.applySettings()
