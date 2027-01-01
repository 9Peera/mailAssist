# MailAssist - the easy way to sign in
# Copyright (C) 2027 Peera Pilarit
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
from ..core import oauth, providers, service, storage
from ..core.errors import MailError
from ..lang import L, errorText, refusedText
from . import clipboard, setupGuide

MORE = wx.ID_MORE


def driveAssistClient():
	"""The Google Client ID the user already entered in DriveAssist, if any."""
	path = os.path.join(globalVars.appArgs.configPath, "driveAssist", "accounts.dat")
	try:
		client = json.loads(storage.readBytes(path).decode("utf-8")).get("client", {})
	except (OSError, ValueError):
		return None
	return {k: client.get(k, "") for k in ("client_id", "client_secret")} if oauth.validClient("google", client) else None


def findClient(store, kind):
	client = store.client(kind)
	if oauth.validClient(kind, client):
		return client
	return driveAssistClient() if kind == "google" else None


def testSignIn(store, account):
	"""Blocking."""
	if account["auth"] == "password":
		credentials = ("password", account["password"])
	elif account["auth"] == "graph":
		def credentials(force=False):
			return store.credentials(account, force, False)[1]
	else:
		credentials = store.credentials(account, stored=False)
	service.testAccount(account, credentials)


def looksWrong(account):
	"""A Gmail 'app password' that cannot be one is almost certainly the user's real password."""
	return account["provider"] == "gmail" and account["auth"] == "password" and not re.fullmatch("[A-Za-z]{16}", account["password"])


def warnRealPassword(dialog):
	feedback.play("error")
	if feedback.ask(L("รหัสที่ใส่ไม่ใช่รหัสผ่านสำหรับแอป ซึ่งเป็นตัวอักษรภาษาอังกฤษ 16 ตัว Gmail ไม่รับรหัสผ่านปกติในโปรแกรมอีเมล MailAssist จึงยังไม่ได้ส่งรหัสนี้ออกไป\nต้องการเปิดวิธีตั้งค่าทีละขั้นหรือไม่",
		"This is not an app password, which has 16 English letters. Gmail does not accept your normal password in mail programs, so MailAssist has not sent it.\nOpen the step-by-step help?"), dialog):
		dialog.guide()


def finish(dialog, store, account, error):
	"""Explain a failed test or save the account. True when saved."""
	if error:
		feedback.play("error")
		if getattr(error, "part", "") == "smtp":
			if not feedback.ask(L("รับเมลได้ แต่ส่งเมลไม่ได้: %s\nบันทึกไว้อ่านอย่างเดียวก่อนหรือไม่",
				"Receiving works but sending does not: %s\nSave the account for reading only?") % errorText(error), dialog):
				return False
		elif error.code == "auth":
			if feedback.ask(refusedText(account, error) + "\n\n" + L("ต้องการเปิดวิธีตั้งค่าทีละขั้นหรือไม่", "Open the step-by-step help?"), dialog):
				dialog.guide()
			return False
		else:
			feedback.alert(errorText(error), dialog)
			return False
	try:
		store.put(account)
	except OSError as e:
		feedback.alert(L("เข้ารหัสหรือบันทึกบัญชีไม่ได้: %s", "Cannot encrypt or save the account: %s") % e, dialog)
		return False
	return True


class Working:
	"""Background work for a dialog with a main button self.ok."""

	def prepare(self):
		self.cancel = threading.Event()
		self.busy = False

	def _thread(self, fn, done):
		self.busy = True
		self.ok.Disable()

		def end(result, error):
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
			wx.CallAfter(end, result, error)
		threading.Thread(target=run, name="MailAssistAccount", daemon=True).start()

	def browserSignIn(self, kind, client, email, done):
		"""done(token) after the right account signed in."""
		feedback.say(L("เปิดหน้าลงชื่อเข้าใช้ในเบราว์เซอร์แล้ว", "The sign-in page is open in your browser"))

		def ready(result, error):
			if error:
				feedback.error(errorText(error))
				return
			got, token = result
			if got.lower() != email.lower():
				feedback.alert(L("บัญชีที่ลงชื่อเข้าใช้คือ %s ไม่ใช่ %s กรุณาลองใหม่แล้วเลือกบัญชีให้ตรง",
					"You signed in as %s, not %s. Try again and choose the right account") % (got, email), self)
				return
			self.toFront()
			done(token)
		self._thread(lambda: oauth.signIn(kind, client, email, self.cancel), ready)

	def toFront(self):
		"""The browser has the focus at this moment; NVDA may bring its own window forward."""
		try:
			import winUser
			winUser.setForegroundWindow(self.GetHandle())
		except (ImportError, OSError):
			pass
		self.Raise()


def quickMode(store, account):
	"""'app', 'browser' or 'server' when the easy window can do it, else None."""
	info = providers.PROVIDERS[account["provider"]]
	if info.get("appPassword") and account["auth"] == "password":
		return "app"
	if account["auth"] in ("graph", "google"):
		return "browser" if findClient(store, account["auth"]) else None
	return "server" if account["provider"] == "other" and account["imap"][0] and account["smtp"][0] else None


def steps(mode, account):
	name = providers.PROVIDERS[account["provider"]]["name"]
	if mode == "browser":
		return L("""1. กดปุ่มลงชื่อเข้าใช้ในเบราว์เซอร์
2. เลือกบัญชี %s แล้วกดอนุญาต
3. หน้าต่างนี้จะทดสอบและบันทึกให้เอง
MailAssist ไม่เห็นรหัสผ่านของคุณ""", """1. Press Sign in with the browser.
2. Choose the account %s and allow access.
3. This window then tests and saves the account by itself.
MailAssist never sees your password.""") % account["email"]
	if mode == "server":
		return L("""พบเซิร์ฟเวอร์แล้ว: รับเมล %s ส่งเมล %s
ใส่รหัสผ่านเดียวกับที่ใช้เข้าเว็บเมล แล้วกดทดสอบและบันทึก""", """Servers found: incoming %s, outgoing %s
Type the password you use for webmail, then press Test and save.""") % (account["imap"][0], account["smtp"][0])
	second = {
		"gmail": L("พิมพ์ชื่อ MailAssist แล้วกด Create ถ้าหน้านี้เปิดไม่ได้ ให้กดปุ่มเปิดการยืนยันแบบ 2 ขั้นตอนก่อน",
			"Type the name MailAssist and press Create. If the page is not available, first press the 2-Step Verification button."),
		"yahoo": L("ใต้ External connections เลือก Create app password พิมพ์ชื่อ MailAssist แล้วกด Generate password",
			"Under External connections choose Create app password, type MailAssist and press Generate password."),
		"icloud": L("ใน Sign-In and Security เลือก App-Specific Passwords แล้วสร้างรหัสชื่อ MailAssist",
			"In Sign-In and Security choose App-Specific Passwords and make one named MailAssist."),
	}[account["provider"]]
	return L("""%s ให้ใช้รหัสแยกสำหรับโปรแกรมอีเมล ไม่ใช่รหัสผ่านปกติ
1. กดปุ่มเปิดหน้าสร้างรหัส แล้วลงชื่อเข้าใช้บัญชี %s
2. %s
3. คัดลอกรหัสที่ได้ MailAssist จะหยิบรหัสมาใส่ให้เอง แล้วพากลับมาที่หน้าต่างนี้
4. กด Enter เพื่อทดสอบและบันทึก""", """%s wants a separate password for mail programs, not your normal password.
1. Press the button to open the page and sign in as %s.
2. %s
3. Copy the password you get. MailAssist picks it up by itself and brings you back to this window.
4. Press Enter to test and save.""") % (name, account["email"], second)


class QuickDialog(wx.Dialog, Working):
	"""EndModal: ID_OK saved, MORE to open the detailed settings."""

	def __init__(self, parent, store, account, mode):
		super().__init__(parent, title=L("ลงชื่อเข้าใช้ %s", "Sign in: %s") % account["email"])
		self.prepare()
		self.store, self.account, self.mode = store, dict(account), mode
		self.info = providers.PROVIDERS[account["provider"]]
		self.password = None
		self._seen = self._taken = None
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.text = helper.addLabeledControl(L("ขั้นต&อน:", "&Steps:"), wx.TextCtrl, value=steps(mode, account),
			style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, size=(620, 130))
		row = guiHelper.ButtonHelper(wx.HORIZONTAL)
		if mode == "app":
			self._button(row, L("เ&ปิดหน้าสร้างรหัส", "&Open the page"), lambda: self.open(self.info["passwordUrl"]))
			if account["provider"] == "gmail":
				self._button(row, L("เปิดการยืนยันแบบ &2 ขั้นตอน", "Turn on &2-Step Verification"),
					lambda: self.open("https://myaccount.google.com/signinoptions/two-step-verification"))
			helper.addItem(row)
		if mode != "browser":
			self.password = helper.addLabeledControl(L("&รหัสผ่านสำหรับแอป:", "App &password:") if mode == "app" else L("&รหัสผ่าน:", "&Password:"),
				wx.TextCtrl, style=wx.TE_PASSWORD, size=(400, -1))
		row = guiHelper.ButtonHelper(wx.HORIZONTAL)
		self.ok = self._button(row, L("&ลงชื่อเข้าใช้ในเบราว์เซอร์", "Sign &in with the browser") if mode == "browser" else L("&ทดสอบและบันทึก", "&Test and save"), self.go)
		self._button(row, L("วิธีทีละ&ขั้น (F1)", "Step-by-step &help (F1)"), self.guide)
		self._button(row, L("ตั้งค่าแบบละเอี&ยด...", "&Detailed settings..."), lambda: self.leave(MORE))
		self._button(row, L("ยกเลิก", "Cancel"), lambda: self.leave(wx.ID_CANCEL))
		helper.addItem(row)
		self.ok.SetDefault()
		self.Bind(wx.EVT_CHAR_HOOK, self.onKey)
		self.Bind(wx.EVT_CLOSE, lambda e: self.leave(wx.ID_CANCEL))
		self.timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda e: self.watch(), self.timer)
		if mode == "app":
			self._seen = clipboard.sequence()  # what was copied before this window opened is not looked at
			self.timer.Start(600)
		self.Bind(wx.EVT_WINDOW_DESTROY, self.onDestroy)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.text.SetInsertionPoint(0)
		(self.password if mode == "server" else self.text).SetFocus()

	def _button(self, row, label, fn):
		b = row.addButton(self, label=label)
		b.Bind(wx.EVT_BUTTON, lambda e: fn())
		return b

	def onKey(self, evt):
		code = evt.GetKeyCode()
		if code == wx.WXK_F1:
			self.guide()
		elif code == wx.WXK_ESCAPE:
			self.leave(wx.ID_CANCEL)
		elif code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.FindFocus() in (self.password, self.text):
			self.go()
		else:
			evt.Skip()

	def onDestroy(self, evt):
		if evt.GetEventObject() is self:
			self.timer.Stop()  # closed together with its parent, for example when NVDA exits
		evt.Skip()

	def leave(self, result):
		self.cancel.set()
		self.timer.Stop()
		self.EndModal(result)

	def guide(self):
		setupGuide.show(self, self.info["name"], self.account["provider"], self.account["auth"])

	def open(self, url):
		webbrowser.open(url)
		feedback.say(L("เปิดหน้าเว็บแล้ว คัดลอกรหัสเมื่อสร้างเสร็จ", "The page is open. Copy the password when you have made it"))

	def watch(self):
		now = clipboard.sequence()
		if now == self._seen or self.busy:
			return
		copied = clipboard.text()
		if copied is None:
			return  # try again at the next tick
		self._seen = now
		found = clipboard.appPassword(self.account["provider"], copied)
		if found:
			self._taken = now
		if found and found != self.password.GetValue():
			self.password.SetValue(found)
			self.toFront()
			self.ok.SetFocus()
			feedback.notify(L("ได้รหัสที่คัดลอกแล้ว กด Enter เพื่อทดสอบและบันทึก", "Got the password you copied. Press Enter to test and save"))

	def go(self):
		if self.busy:
			return
		if self.mode == "browser":
			kind = self.account["auth"]
			client = findClient(self.store, kind)

			def signed(token):
				self.account["token"] = token
				if client != self.store.client(kind):
					self.store.setClient(kind, client)  # found in DriveAssist
				self.test()
			self.browserSignIn(kind, client, self.account["email"], signed)
			return
		value = self.password.GetValue()
		self.account["password"] = "".join(value.split()) if self.mode == "app" else value
		if not self.account["password"]:
			(self.text if self.mode == "app" else self.password).SetFocus()
			feedback.error(L("ยังไม่มีรหัส เปิดหน้าสร้างรหัสแล้วคัดลอกรหัสก่อน", "No password yet. Open the page, make one and copy it") if self.mode == "app"
				else L("ยังไม่ได้ใส่รหัสผ่าน", "The password is empty"))
			return
		if looksWrong(self.account):
			self.password.SetFocus()
			warnRealPassword(self)
			return
		self.test()

	def test(self):
		feedback.say(L("กำลังทดสอบการรับและส่งเมล", "Testing receiving and sending"))

		def done(_result, error):
			if finish(self, self.store, self.account, error):
				if self._taken is not None and clipboard.sequence() == self._taken:
					clipboard.clear()  # only if it still holds the password
				self.leave(wx.ID_OK)
		self._thread(lambda: testSignIn(self.store, self.account), done)
