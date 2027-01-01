# MailAssist - accounts
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import threading
import webbrowser

import wx
from gui import guiHelper

from .. import feedback
from ..core import accounts, oauth, providers, transfer
from ..core.errors import MailError
from ..lang import L, conf, errorText
from . import setupGuide, signIn
from .signIn import Working, driveAssistClient

SECURITY = (("ssl", "SSL/TLS"), ("starttls", "STARTTLS"))


class AddressDialog(wx.Dialog):
	"""Step 1: only the address. Everything else is looked up."""

	def __init__(self, parent):
		super().__init__(parent, title=L("เพิ่มบัญชีอีเมล", "Add an e-mail account"))
		self.choice = None
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.email = helper.addLabeledControl(L("ที่อยู่&อีเมล:", "&E-mail address:"), wx.TextCtrl, size=(380, -1))
		b = helper.addItem(wx.Button(self, label=L("เลือก&ผู้ให้บริการเอง...", "Choose the &provider myself...")))
		b.Bind(wx.EVT_BUTTON, lambda e: self.choose())
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.FindWindowById(wx.ID_OK, self).SetLabel(L("&ถัดไป", "&Next"))
		self.Bind(wx.EVT_BUTTON, self.onOk, id=wx.ID_OK)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.email.SetFocus()

	def valid(self):
		from ..core.mime import splitAddresses
		good, bad = splitAddresses(self.email.GetValue())
		if len(good) != 1 or bad:
			feedback.error(L("ที่อยู่อีเมลไม่ถูกต้อง", "The address is not valid"))
			self.email.SetFocus()
			return False
		self.address = good[0][1]
		return True

	def choose(self):
		if not self.valid():
			return
		names = [providers.PROVIDERS[k]["name"] for k in providers.ORDER[:-1]] + [L("อื่นๆ (ใส่เซิร์ฟเวอร์เอง)", "Other (enter the servers)")]
		dlg = wx.SingleChoiceDialog(self, L("ผู้ให้บริการ:", "Provider:"), L("เลือกผู้ให้บริการ", "Choose the provider"), names)
		if feedback.modal(dlg) == wx.ID_OK:
			self.choice = providers.ORDER[dlg.GetSelection()]
			self.EndModal(wx.ID_OK)

	def onOk(self, evt):
		if self.valid():
			self.EndModal(wx.ID_OK)


class EditDialog(wx.Dialog, Working):
	"""Every setting of an account. Saving always tests receiving and sending first."""

	def __init__(self, parent, store, account, isNew, guessed=False):
		super().__init__(parent, title=L("ตั้งค่าบัญชี %s", "Account settings: %s") % account["email"])
		self.store, self.account, self.isNew = store, account, isNew
		self.info = providers.PROVIDERS[account["provider"]]
		self.token = account.get("token") if account["auth"] in self.info["auths"] else None  # 0.1 used IMAP for Microsoft
		self.prepare()
		main = wx.BoxSizer(wx.VERTICAL)
		self.helper = helper = guiHelper.BoxSizerHelper(self, sizer=main)
		b = helper.addItem(wx.Button(self, label=L("วิธีตั้งค่าทีละ&ขั้น (F1)", "Step-by-step &help (F1)")))
		b.Bind(wx.EVT_BUTTON, lambda e: self.guide())
		self.name = helper.addLabeledControl(L("&ชื่อที่ผู้รับจะเห็น:", "&Your name, as others see it:"), wx.TextCtrl, size=(400, -1))
		self.name.SetValue(account["name"])
		self.method = None
		if len(self.info["auths"]) > 1:
			labels = {"password": L("รหัสผ่านสำหรับแอป (ง่ายที่สุด)", "App password (easiest)"),
				"google": L("ลงชื่อเข้าใช้ Google ด้วย Client ID ของฉัน", "Google sign-in with my own Client ID")}
			self.method = helper.addLabeledControl(L("&วิธีลงชื่อเข้าใช้:", "Sign-in &method:"), wx.Choice, choices=[labels[a] for a in self.info["auths"]])
			self.method.SetSelection(self.info["auths"].index(account["auth"]))
			self.method.Bind(wx.EVT_CHOICE, lambda e: self.update())
		self.passwordParts, self.oauthParts, self.jsonParts = [], [], []
		if "password" in self.info["auths"]:
			label = L("&รหัสผ่านสำหรับแอป:", "App &password:") if self.info.get("appPassword") else L("&รหัสผ่าน:", "&Password:")
			self.password = helper.addLabeledControl(label, wx.TextCtrl, style=wx.TE_PASSWORD, size=(400, -1))
			self.password.SetValue(account.get("password", ""))
			self.passwordParts.append(self.password)
			if self.info.get("passwordUrl"):
				b = helper.addItem(wx.Button(self, label=L("เปิดหน้า&สร้างรหัสผ่านสำหรับแอป", "Open the page to &create an app password")))
				b.Bind(wx.EVT_BUTTON, lambda e: webbrowser.open(self.info["passwordUrl"]))
				self.passwordParts.append(b)
		self.kind = next((a for a in self.info["auths"] if a != "password"), None)
		if self.kind:
			client = store.client(self.kind)
			self.clientId = helper.addLabeledControl("&Client ID:", wx.TextCtrl, size=(460, -1))
			self.clientId.SetValue(client.get("client_id", ""))
			self.oauthParts.append(self.clientId)
			if self.kind == "google":
				self.secret = helper.addLabeledControl("Client &Secret:", wx.TextCtrl, style=wx.TE_PASSWORD, size=(460, -1))
				self.secret.SetValue(client.get("client_secret", ""))
				row = guiHelper.ButtonHelper(wx.HORIZONTAL)
				b = row.addButton(self, label=L("เลือกไฟล์ &JSON จาก Google...", "Choose the Google &JSON file..."))
				b.Bind(wx.EVT_BUTTON, lambda e: self.importJson())
				b2 = row.addButton(self, label=L("ใช้ Client ID จาก &DriveAssist", "Use the Client ID from &DriveAssist"))
				b2.Bind(wx.EVT_BUTTON, lambda e: self.importDrive())
				helper.addItem(row)
				self.oauthParts += [self.secret, b, b2]
			self.signButton = helper.addItem(wx.Button(self, label=L("&ลงชื่อเข้าใช้ในเบราว์เซอร์", "Sign &in with the browser")))
			self.signButton.Bind(wx.EVT_BUTTON, lambda e: self.signIn())
			self.oauthParts.append(self.signButton)
		self.servers = None
		if account["provider"] == "other":
			self.servers = {}
			self.username = helper.addLabeledControl(L("ชื่อผู้&ใช้:", "&User name:"), wx.TextCtrl, size=(400, -1))
			self.username.SetValue(account["username"])
			for kind, th, en in (("imap", "รับเมล (IMAP)", "incoming (IMAP)"), ("smtp", "ส่งเมล (SMTP)", "outgoing (SMTP)")):
				host = helper.addLabeledControl(L("เซิร์ฟเวอร์%s:", "Server, %s:") % L(th, en), wx.TextCtrl, size=(400, -1))
				port = helper.addLabeledControl(L("พอร์ต%s:", "Port, %s:") % L(th, en), wx.TextCtrl)
				sec = helper.addLabeledControl(L("การเข้ารหัส%s:", "Encryption, %s:") % L(th, en), wx.Choice, choices=[s[1] for s in SECURITY])
				host.SetValue(account[kind][0])
				port.SetValue(str(account[kind][1]))
				sec.SetSelection([s[0] for s in SECURITY].index(account[kind][2]))
				self.servers[kind] = (host, port, sec)
		self.signature = helper.addLabeledControl(L("ลายเ&ซ็น:", "Si&gnature:"), wx.TextCtrl, style=wx.TE_MULTILINE, size=(400, 70))
		self.signature.SetValue(account.get("signature", ""))
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.ok = self.FindWindowById(wx.ID_OK, self)
		self.ok.SetLabel(L("ทดสอบและบันทึก", "Test and save"))
		self.Bind(wx.EVT_BUTTON, lambda e: self.save(), id=wx.ID_OK)
		self.Bind(wx.EVT_BUTTON, lambda e: self.quit(), id=wx.ID_CANCEL)
		self.Bind(wx.EVT_CLOSE, lambda e: self.quit())
		self.Bind(wx.EVT_CHAR_HOOK, lambda e: self.guide() if e.GetKeyCode() == wx.WXK_F1 else e.Skip())
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.update()
		self.name.SetFocus()
		if guessed:
			wx.CallAfter(feedback.say, L("ค้นหาเซิร์ฟเวอร์ไม่พบ ใส่ค่าที่คาดเดาไว้ให้ กรุณาตรวจสอบกับผู้ดูแลอีเมล",
				"The servers were not found. The values shown are a guess; check them with your e-mail administrator"))
		if isNew:
			wx.CallAfter(feedback.say, L("กด F1 เพื่ออ่านวิธีตั้งค่าทีละขั้น", "Press F1 for step-by-step help"))

	def guide(self):
		setupGuide.show(self, self.info["name"], self.account["provider"], self.auth())

	def auth(self):
		return self.info["auths"][self.method.GetSelection()] if self.method else self.info["auths"][0]

	def update(self):
		password = self.auth() == "password"
		for c in self.passwordParts:
			c.Enable(password)
		for c in self.oauthParts:
			c.Enable(not password)

	def quit(self):
		self.cancel.set()
		self.EndModal(wx.ID_CANCEL)

	# ------------------------------------------------------------ OAuth

	def _client(self):
		return {"client_id": self.clientId.GetValue().strip(), "client_secret": self.secret.GetValue().strip() if self.kind == "google" else ""}

	@staticmethod
	def _clientKeys(client):
		return {k: client.get(k, "") for k in ("client_id", "client_secret")}

	def _setClient(self, client):
		self.clientId.SetValue(client["client_id"])
		self.secret.SetValue(client["client_secret"])
		self.signButton.SetFocus()
		feedback.notify(L("ใส่ Client ID แล้ว", "Client ID filled in"))

	def importJson(self):
		dlg = wx.FileDialog(self, L("เลือกไฟล์ JSON", "Choose the JSON file"), wildcard="JSON (*.json)|*.json", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
		if feedback.modal(dlg) == wx.ID_OK:
			try:
				self._setClient(oauth.readGoogleJson(dlg.GetPath()))
			except MailError as e:
				feedback.error(errorText(e))

	def importDrive(self):
		client = driveAssistClient()
		if client:
			self._setClient(client)
		else:
			feedback.error(L("ไม่พบ Client ID ใน DriveAssist", "DriveAssist has no Client ID"))

	def signIn(self):
		if self.busy:
			return
		client = self._client()
		if not oauth.validClient(self.kind, client):
			self.clientId.SetFocus()
			feedback.error(errorText(MailError("no_client")))
			return

		def signed(token):
			self.token = token
			if client != self._clientKeys(self.store.client(self.kind)):
				self.store.setClient(self.kind, client)
			self.ok.SetFocus()
			feedback.notify(L("ลงชื่อเข้าใช้แล้ว กดทดสอบและบันทึก", "Signed in. Now press Test and save"))
		self.browserSignIn(self.kind, client, self.account["email"], signed)

	# ------------------------------------------------------------ saving

	def collect(self):
		a = dict(self.account, name=self.name.GetValue().strip(), signature=self.signature.GetValue().strip(), auth=self.auth())
		if a["auth"] == "password":
			value = self.password.GetValue()
			# Google and Apple show app passwords in groups; the spaces are not part of them
			a["password"] = "".join(value.split()) if self.info.get("appPassword") else value
			a.pop("token", None)
			if not a["password"]:
				self.password.SetFocus()
				raise MailError("input", L("ยังไม่ได้ใส่รหัสผ่าน", "The password is empty"))
		else:
			a.pop("password", None)
			if not self.token:
				self.signButton.SetFocus()
				raise MailError("input", L("กดลงชื่อเข้าใช้ในเบราว์เซอร์ก่อน", "Sign in with the browser first"))
			a["token"] = self.token
		if self.servers:
			a["username"] = self.username.GetValue().strip()
			for kind, (host, port, sec) in self.servers.items():
				if not host.GetValue().strip() or not port.GetValue().strip().isdecimal() or not 0 < int(port.GetValue()) < 65536:
					host.SetFocus()
					raise MailError("input", L("ชื่อเซิร์ฟเวอร์หรือพอร์ตไม่ถูกต้อง", "The server name or port is not valid"))
				a[kind] = [host.GetValue().strip(), int(port.GetValue()), SECURITY[sec.GetSelection()][0]]
		return a

	def save(self):
		if self.busy:
			return
		try:
			account = self.collect()
		except MailError as e:
			feedback.error(e.detail)
			return
		if signIn.looksWrong(account):
			self.password.SetFocus()
			signIn.warnRealPassword(self)
			return
		feedback.say(L("กำลังทดสอบการรับและส่งเมล", "Testing receiving and sending"))

		def done(_result, error):
			if signIn.finish(self, self.store, account, error):
				self.account = account
				self.EndModal(wx.ID_OK)
		self._thread(lambda: signIn.testSignIn(self.store, account), done)


class AccountsDialog(wx.Dialog):
	instance = None

	@classmethod
	def open(cls, plugin, add=False):
		if not cls.instance:
			import gui
			cls.instance = cls(gui.mainFrame, plugin)
		feedback.show(cls.instance)
		if add:
			wx.CallAfter(cls.instance.add)

	def __init__(self, parent, plugin):
		super().__init__(parent, title=L("บัญชีอีเมล - MailAssist", "E-mail accounts - MailAssist"))
		self.plugin = plugin
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.list = helper.addLabeledControl(L("&บัญชี:", "&Accounts:"), wx.ListBox, size=(480, 160))
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		for label, fn in ((L("เ&พิ่ม...", "A&dd..."), self.add), (L("แ&ก้ไข...", "&Edit..."), self.edit),
			(L("&ลบออกจาก MailAssist", "&Remove from MailAssist"), self.remove),
			(L("&นำเข้าหรือส่งออก...", "I&mport or export..."), self.transfer), (L("ปิด", "Close"), self.Close)):
			b = buttons.addButton(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda e, fn=fn: fn())
		helper.addItem(buttons)
		self.Bind(wx.EVT_CHAR_HOOK, lambda e: self.Close() if e.GetKeyCode() == wx.WXK_ESCAPE else e.Skip())
		self.Bind(wx.EVT_CLOSE, self.onClose)
		self.fill()
		self.SetSizerAndFit(main)
		self.CentreOnScreen()

	def fill(self, select=0):
		self.accounts = self.plugin.service.store.all()
		rows = []
		for a in self.accounts:
			worker = self.plugin.service.workers.get(a["id"])
			state = errorText(worker.error) if worker and worker.error else L("พร้อมใช้งาน", "ready")
			if not a.get("password") and not a.get("token"):
				state = L("ยังไม่ได้ลงชื่อเข้าใช้ กดแก้ไข", "not signed in, press Edit")
			if a["auth"] == "microsoft":
				state += L(", ใช้วิธีเดิมของรุ่น 0.1 กดแก้ไขเพื่อเปลี่ยนเป็น Microsoft Graph", ", uses the 0.1 method; press Edit to change to Microsoft Graph")
			rows.append("%s, %s, %s" % (a["email"], providers.PROVIDERS[a["provider"]]["name"], state))
		self.list.Set(rows or [L("ยังไม่มีบัญชี กดปุ่มเพิ่ม", "No accounts yet. Press Add")])
		self.list.SetSelection(min(select, max(0, len(rows) - 1)))
		self.list.SetFocus()

	def _current(self):
		i = self.list.GetSelection()
		if 0 <= i < len(self.accounts):
			return self.accounts[i]
		feedback.say(L("ยังไม่มีบัญชี", "No accounts yet"))

	def add(self):
		dlg = AddressDialog(self)
		if feedback.modal(dlg) != wx.ID_OK:
			return
		email, choice = dlg.address, dlg.choice
		if self.plugin.service.store.byEmail(email):
			feedback.error(L("มีบัญชีนี้อยู่แล้ว ใช้ปุ่มแก้ไขแทน", "This account already exists. Use Edit"))
			return

		def found(key, servers):
			if not self:
				return
			account = accounts.newAccount(email, key, servers)
			guessed = bool(servers and servers.get("guess"))
			if guessed or (choice == "other" and key == "other"):
				self._edit(account, True, guessed)
			else:
				self._signIn(account, True)
		if choice and choice != "other":
			found(choice, None)
			return
		known = self.plugin.service.store.domains().get(providers.domainOf(email))
		if known and not choice:
			found(known["provider"], known)
			return
		busy = feedback.Busy(L("กำลังค้นหาการตั้งค่า", "Looking up the settings"))

		def run():
			key, servers = providers.discover(email)
			wx.CallAfter(busy.done)
			if choice == "other" and key in ("workspace", "microsoft"):
				# Typing a password would always be refused there
				wx.CallAfter(feedback.say, L("อีเมลนี้อยู่กับ %s ซึ่งต้องลงชื่อเข้าใช้ผ่านเบราว์เซอร์", "This address is at %s, which needs a browser sign-in")
					% providers.PROVIDERS[key]["name"])
			elif choice == "other" and key != "other":
				servers = {k: providers.PROVIDERS[key][k] for k in ("imap", "smtp")}
				key = "other"
			wx.CallAfter(found, key, servers)
		threading.Thread(target=run, name="MailAssistDiscover", daemon=True).start()

	def _signIn(self, account, isNew):
		"""The easy window when it can handle this account, otherwise every setting."""
		store = self.plugin.service.store
		mode = signIn.quickMode(store, account)
		if mode:
			result = feedback.modal(signIn.QuickDialog(self, store, account, mode))
			if result == wx.ID_OK:
				self._saved(account)
			if result != signIn.MORE:
				return
		self._edit(account, isNew)

	def _edit(self, account, isNew, guessed=False):
		dlg = EditDialog(self, self.plugin.service.store, account, isNew, guessed)
		if feedback.modal(dlg) == wx.ID_OK:
			self._saved(account)

	def _saved(self, before):
		saved = self.plugin.service.store.get(before["id"])
		self.plugin.service.start(saved, clear=saved["auth"] != before["auth"])
		self.plugin.accountsChanged()
		self.fill(next((i for i, a in enumerate(self.plugin.service.store.all()) if a["id"] == saved["id"]), 0))
		feedback.notify(L("บันทึกบัญชีแล้ว กำลังดาวน์โหลดเมลไว้อ่านออฟไลน์อยู่เบื้องหลัง กด NVDA+Windows+M แล้ว I เพื่อเปิดกล่องจดหมาย",
			"Account saved. Mail is being downloaded in the background. Press NVDA+Windows+M then I to open the inbox"))

	def edit(self):
		account = self._current()
		if account:
			if account.get("password") or account.get("token"):
				self._edit(account, False)
			else:
				self._signIn(account, False)

	# ------------------------------------------------------------ settings files

	def transfer(self):
		names = [L("นำเข้าจากไฟล์", "Import from a file"), L("ส่งออกการตั้งค่าของฉัน ไม่รวมรหัสผ่าน", "Export my settings, without passwords"),
			L("สร้างไฟล์ลงชื่อเข้าใช้สำหรับคนในองค์กร", "Make a sign-in file for people in my organisation")]
		dlg = wx.SingleChoiceDialog(self, L("ต้องการทำอะไร:", "What do you want to do:"), L("นำเข้าหรือส่งออก", "Import or export"), names)
		if feedback.modal(dlg) == wx.ID_OK:
			(self.importFile, self.exportMine, self.exportOrganisation)[dlg.GetSelection()]()

	def _write(self, text, name):
		dlg = wx.FileDialog(self, L("บันทึกไฟล์", "Save the file"), defaultFile=name, wildcard="MailAssist (*.json)|*.json",
			style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
		if feedback.modal(dlg) != wx.ID_OK:
			return
		try:
			with open(dlg.GetPath(), "w", encoding="utf-8") as f:
				f.write(text)
		except OSError as e:
			feedback.error(L("บันทึกไม่ได้: %s", "Cannot save: %s") % (e.strerror or e))
			return
		feedback.notify(L("บันทึกไฟล์แล้ว", "File saved"))

	def exportMine(self):
		service = self.plugin.service
		if feedback.ask(L("ไฟล์นี้ไม่มีรหัสผ่านหรือเมล แต่มีที่อยู่อีเมล ชื่อ ลายเซ็น แม่แบบ และคนสำคัญของคุณ และเปิดอ่านได้โดยไม่เข้ารหัส เก็บไว้ในที่ปลอดภัย ต้องการบันทึกหรือไม่",
			"The file has no passwords or mail, but it has your addresses, name, signatures, templates and important people, and it is not encrypted. Keep it in a safe place. Save it?"), self):
			self._write(transfer.exportMine(service.store, service.prefs, conf()), "MailAssist-settings.json")

	def exportOrganisation(self):
		try:
			text = transfer.exportOrganisation(self.plugin.service.store)
		except MailError as e:
			feedback.alert(errorText(e), self)
			return
		data = transfer.parse(text)
		lines = [L("ไฟล์นี้มี:", "The file contains:")] + self._contents(data)
		if data["clients"].get("google"):
			lines.append(L("Client ID ของ Google ควรแจกเฉพาะคนในองค์กร ถ้าโปรเจกต์เป็นแบบ External และยังไม่ผ่านการยืนยัน จะรับผู้ใช้ได้ไม่เกิน 100 คน",
				"Give the Google Client ID only to people in your organisation. An External project that is not verified accepts at most 100 users"))
		lines.append(L("ไม่มีที่อยู่อีเมลหรือรหัสผ่านของคุณ ต้องการบันทึกหรือไม่", "Your address and password are not in it. Save it?"))
		if feedback.ask("\n".join(lines), self):
			self._write(text, "MailAssist-organisation.json")

	def _contents(self, data):
		lines = []
		for domain, place in data["domains"].items():
			if place["provider"] == "other":
				lines.append(L("อีเมล @%s ใช้เซิร์ฟเวอร์ %s และ %s", "Mail for @%s uses the servers %s and %s") % (domain, place["imap"][0], place["smtp"][0]))
			else:
				lines.append(L("อีเมล @%s ใช้ %s", "Mail for @%s uses %s") % (domain, providers.PROVIDERS[place["provider"]]["name"]))
		for a in data["accounts"]:
			lines.append(L("บัญชี ", "Account ") + a["email"] + (" (%s)" % a["imap"][0] if a["provider"] == "other" else ""))
		for service in data["clients"]:
			own = self.plugin.service.store.ownClients().get(service)
			lines.append("Client ID: " + service.capitalize() + (L(" แทนที่ค่าที่มีอยู่", ", replacing yours") if own and own["client_id"] != data["clients"][service]["client_id"] else ""))
		if data["templates"]:
			lines.append(L("แม่แบบ %d รายการ", "%d templates") % len(data["templates"]))
		if data["vip"]:
			lines.append(L("คนสำคัญ %d คน", "%d important people") % len(data["vip"]))
		if data["settings"]:
			lines.append(L("การตั้งค่าของ MailAssist", "MailAssist settings"))
		return lines

	def importFile(self):
		dlg = wx.FileDialog(self, L("เลือกไฟล์ตั้งค่า", "Choose the settings file"), wildcard="MailAssist (*.json)|*.json", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
		if feedback.modal(dlg) != wx.ID_OK:
			return
		try:
			data = transfer.read(dlg.GetPath())
		except MailError as e:
			feedback.alert(errorText(e), self)
			return
		text = "\n".join([L("ไฟล์นี้จะเพิ่ม:", "This file adds:")] + self._contents(data)
			+ [L("นำเข้าเฉพาะไฟล์จากคนที่เชื่อถือ เพราะรหัสผ่านของคุณจะถูกส่งไปยังเซิร์ฟเวอร์ที่ระบุไว้ ต้องการนำเข้าหรือไม่",
				"Import only files from someone you trust, because your password will be sent to the servers named here. Import it?")])
		if not feedback.ask(text, self):
			return
		service = self.plugin.service
		added = transfer.apply(data, service.store, service.prefs)
		for key, value in data["settings"].items():
			conf()[key] = value
		for account in added:
			service.start(account)
		self.plugin.accountsChanged()
		self.plugin.applySettings()
		self.fill()
		feedback.notify(L("นำเข้าแล้ว เลือกบัญชีแล้วกดแก้ไขเพื่อลงชื่อเข้าใช้", "Imported. Choose an account and press Edit to sign in") if added
			else L("นำเข้าแล้ว", "Imported"))

	def remove(self):
		account = self._current()
		if account and feedback.ask(L("ลบ %s และเมลออฟไลน์ออกจากเครื่องนี้หรือไม่ เมลบนเซิร์ฟเวอร์จะไม่ถูกลบ",
			"Remove %s and its offline mail from this computer? Mail on the server is not deleted") % account["email"], self):
			self.plugin.service.removeAccount(account["id"])
			self.plugin.accountsChanged()
			self.fill()
			feedback.notify(L("ลบบัญชีแล้ว", "Account removed"))

	def onClose(self, evt):
		AccountsDialog.instance = None
		self.Destroy()
