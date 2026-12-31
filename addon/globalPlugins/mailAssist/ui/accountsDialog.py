# MailAssist - accounts
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import json
import os
import re
import threading
import webbrowser

import globalVars
import wx
from gui import guiHelper

from .. import feedback
from ..core import accounts, oauth, providers, service, storage
from ..core.errors import MailError
from ..lang import L, errorText, refusedText
from . import setupGuide

SECURITY = (("ssl", "SSL/TLS"), ("starttls", "STARTTLS"))


def driveAssistClient():
	"""The Google Client ID the user already entered in DriveAssist, if any."""
	path = os.path.join(globalVars.appArgs.configPath, "driveAssist", "accounts.dat")
	try:
		client = json.loads(storage.readBytes(path).decode("utf-8")).get("client", {})
	except (OSError, ValueError):
		return None
	return {k: client.get(k, "") for k in ("client_id", "client_secret")} if oauth.validClient("google", client) else None


class AddressDialog(wx.Dialog):
	"""Step 1: the address and, if wanted, the provider."""

	def __init__(self, parent):
		super().__init__(parent, title=L("เพิ่มบัญชีอีเมล", "Add an e-mail account"))
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.email = helper.addLabeledControl(L("ที่อยู่&อีเมล:", "&E-mail address:"), wx.TextCtrl, size=(380, -1))
		self.provider = helper.addLabeledControl(L("&ผู้ให้บริการ:", "&Provider:"), wx.Choice, choices=[L("ค้นหาให้อัตโนมัติ", "Find automatically")]
			+ [providers.PROVIDERS[k]["name"] for k in providers.ORDER[:-1]] + [L("อื่นๆ (ใส่เซิร์ฟเวอร์เอง)", "Other (enter the servers)")])
		self.provider.SetSelection(0)
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.Bind(wx.EVT_BUTTON, self.onOk, id=wx.ID_OK)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.email.SetFocus()

	def onOk(self, evt):
		from ..core.mime import splitAddresses
		good, bad = splitAddresses(self.email.GetValue())
		if len(good) != 1 or bad:
			feedback.error(L("ที่อยู่อีเมลไม่ถูกต้อง", "The address is not valid"))
			self.email.SetFocus()
			return
		self.address = good[0][1]
		i = self.provider.GetSelection()
		self.choice = providers.ORDER[i - 1] if i else None
		self.EndModal(wx.ID_OK)


class EditDialog(wx.Dialog):
	"""Step 2: sign in. Saving always tests receiving and sending first."""

	def __init__(self, parent, store, account, isNew, guessed=False):
		super().__init__(parent, title=L("ตั้งค่าบัญชี %s", "Account settings: %s") % account["email"])
		self.store, self.account, self.isNew = store, account, isNew
		self.info = providers.PROVIDERS[account["provider"]]
		self.token = account.get("token") if account["auth"] in self.info["auths"] else None  # 0.1 used IMAP for Microsoft
		self.cancel = threading.Event()
		self.busy = False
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

	def _thread(self, fn, done):
		self.busy = True
		self.ok.Disable()

		def finish(result, error):
			if not self or self.cancel.is_set():
				return
			self.busy = False
			self.ok.Enable()
			done(result, error)

		def run():
			try:
				result, error = fn(), None
			except MailError as e:
				result, error = None, e
			except Exception as e:
				result, error = None, MailError("unexpected", str(e))
			wx.CallAfter(finish, result, error)
		threading.Thread(target=run, name="MailAssistAccount", daemon=True).start()

	def signIn(self):
		if self.busy:
			return
		client = self._client()
		if not oauth.validClient(self.kind, client):
			self.clientId.SetFocus()
			feedback.error(errorText(MailError("no_client")))
			return
		email = self.account["email"]
		feedback.say(L("เปิดหน้าลงชื่อเข้าใช้ในเบราว์เซอร์แล้ว", "The sign-in page is open in your browser"))

		def done(result, error):
			if error:
				feedback.error(errorText(error))
				return
			got, token = result
			if got.lower() != email.lower():
				feedback.alert(L("บัญชีที่ลงชื่อเข้าใช้คือ %s ไม่ใช่ %s กรุณาลองใหม่แล้วเลือกบัญชีให้ตรง",
					"You signed in as %s, not %s. Try again and choose the right account") % (got, email), self)
				return
			self.token = token
			self.store.setClient(self.kind, client)
			self.Raise()
			self.ok.SetFocus()
			feedback.notify(L("ลงชื่อเข้าใช้แล้ว กดทดสอบและบันทึก", "Signed in. Now press Test and save"))
		self._thread(lambda: oauth.signIn(self.kind, client, email, self.cancel), done)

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
		if account["provider"] == "gmail" and account["auth"] == "password" and not re.fullmatch("[A-Za-z]{16}", account["password"]):
			# Do not even send it: this is almost certainly the user's real Google password
			self.password.SetFocus()
			feedback.play("error")
			if feedback.ask(L("รหัสที่ใส่ไม่ใช่รหัสผ่านสำหรับแอป ซึ่งเป็นตัวอักษรภาษาอังกฤษ 16 ตัว Gmail ไม่รับรหัสผ่านปกติในโปรแกรมอีเมล MailAssist จึงยังไม่ได้ส่งรหัสนี้ออกไป\nต้องการเปิดวิธีตั้งค่าทีละขั้นหรือไม่",
				"This is not an app password, which has 16 English letters. Gmail does not accept your normal password in mail programs, so MailAssist has not sent it.\nOpen the step-by-step help?"), self):
				self.guide()
			return
		feedback.say(L("กำลังทดสอบการรับและส่งเมล", "Testing receiving and sending"))

		def test():
			if account["auth"] == "password":
				credentials = ("password", account["password"])
			elif account["auth"] == "graph":
				def credentials(force=False):
					return self.store.credentials(account, force, False)[1]
			else:
				credentials = self.store.credentials(account, stored=False)
			service.testAccount(account, credentials)

		def done(_result, error):
			if error:
				feedback.play("error")
				if getattr(error, "part", "") == "smtp":
					if not feedback.ask(L("รับเมลได้ แต่ส่งเมลไม่ได้: %s\nบันทึกไว้อ่านอย่างเดียวก่อนหรือไม่",
						"Receiving works but sending does not: %s\nSave the account for reading only?") % errorText(error), self):
						return
				elif error.code == "auth":
					if feedback.ask(refusedText(account, error) + "\n\n" + L("ต้องการเปิดวิธีตั้งค่าทีละขั้นหรือไม่", "Open the step-by-step help?"), self):
						self.guide()
					return
				else:
					feedback.alert(errorText(error), self)
					return
			try:
				self.store.put(account)
			except OSError as e:
				feedback.alert(L("เข้ารหัสหรือบันทึกบัญชีไม่ได้: %s", "Cannot encrypt or save the account: %s") % e, self)
				return
			self.account = account
			self.EndModal(wx.ID_OK)
		self._thread(test, done)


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
			(L("&ลบออกจาก MailAssist", "&Remove from MailAssist"), self.remove), (L("ปิด", "Close"), self.Close)):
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
			if self:
				account = accounts.newAccount(email, key, servers)
				self._edit(account, True, bool(servers and servers.get("guess")))
		if choice and choice != "other":
			found(choice, None)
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

	def _edit(self, account, isNew, guessed=False):
		dlg = EditDialog(self, self.plugin.service.store, account, isNew, guessed)
		if feedback.modal(dlg) == wx.ID_OK:
			saved = self.plugin.service.store.get(account["id"])
			self.plugin.service.start(saved, clear=saved["auth"] != account["auth"])
			self.plugin.accountsChanged()
			self.fill(next((i for i, a in enumerate(self.plugin.service.store.all()) if a["id"] == account["id"]), 0))
			feedback.notify(L("บันทึกบัญชีแล้ว กำลังดาวน์โหลดเมลไว้อ่านออฟไลน์อยู่เบื้องหลัง กด NVDA+Windows+M แล้ว I เพื่อเปิดกล่องจดหมาย",
				"Account saved. Mail is being downloaded in the background. Press NVDA+Windows+M then I to open the inbox"))

	def edit(self):
		account = self._current()
		if account:
			self._edit(account, False)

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
