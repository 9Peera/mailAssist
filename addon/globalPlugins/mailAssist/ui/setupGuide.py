# MailAssist - step-by-step help for adding an account
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import webbrowser

import wx
from gui import guiHelper

from .. import feedback
from ..lang import L

_APP = {"gmail": "https://myaccount.google.com/apppasswords", "yahoo": "https://login.yahoo.com/account/security",
	"icloud": "https://account.apple.com/account/manage"}


def guide(provider, auth):
	"""(text, [(button label, web page)])"""
	open_ = L("เปิดหน้าเว็บ", "Open the web page")
	last = L("กลับมาที่หน้าต่างนี้ วางรหัสในช่องรหัสผ่านสำหรับแอป แล้วกดปุ่มทดสอบและบันทึก",
		"Come back to this window, paste it into the App password box and press Test and save.")
	why = L("รหัสผ่านสำหรับแอปคือรหัสแยกที่ใช้กับ MailAssist เท่านั้น ผู้ให้บริการรายนี้ไม่รับรหัสผ่านปกติในโปรแกรมอีเมล และคุณยกเลิกรหัสนี้ได้ทุกเมื่อโดยไม่กระทบบัญชี",
		"An app password is a separate password used only by MailAssist. This provider does not accept your normal password in mail programs, and you can cancel an app password at any time.")
	if provider == "gmail" and auth == "password":
		return _steps(why, [
			L("ต้องเปิดการยืนยันแบบ 2 ขั้นตอนของบัญชี Google ก่อน ถ้ายังไม่ได้เปิด กดปุ่มหน้าการยืนยันแบบ 2 ขั้นตอนด้านล่าง",
				"2-Step Verification must be on for your Google account. If it is not, press the 2-Step Verification button below."),
			L("กดปุ่มหน้ารหัสผ่านสำหรับแอป แล้วลงชื่อเข้าใช้บัญชีเดียวกับที่กำลังเพิ่ม", "Press the App passwords button and sign in with the account you are adding."),
			L("ในช่องชื่อแอป (App name) พิมพ์ MailAssist แล้วกดสร้าง (Create)", "In the App name box type MailAssist and press Create."),
			L("คัดลอกรหัส 16 ตัวอักษรที่แสดง รหัสนี้แสดงเพียงครั้งเดียว มีช่องว่างติดมาก็ใช้ได้",
				"Copy the 16 letters shown. They are shown only once. Spaces do not matter."),
			last,
		], L("ถ้าเปิดหน้ารหัสผ่านสำหรับแอปไม่ได้ อาจเป็นบัญชีขององค์กรหรือโรงเรียน ให้เพิ่มบัญชีใหม่แล้วเลือกผู้ให้บริการเป็น Google Workspace ถ้าเปลี่ยนรหัสผ่าน Google ภายหลัง ต้องสร้างรหัสนี้ใหม่",
			"If the App passwords page is not available, this may be a work or school account: add it again and choose Google Workspace. If you change your Google password later, make a new app password."),
			[(L("หน้า&รหัสผ่านสำหรับแอป", "&App passwords page"), _APP["gmail"]),
				(L("หน้าการยืนยันแบบ &2 ขั้นตอน", "&2-Step Verification page"), "https://myaccount.google.com/signinoptions/two-step-verification")])
	if provider == "yahoo":
		return _steps(why, [
			L("กดปุ่มเปิดหน้าเว็บ แล้วลงชื่อเข้าใช้ Yahoo", "Press Open the web page and sign in to Yahoo."),
			L("ใต้หัวข้อ External connections เลือก Create app password", "Under External connections choose Create app password."),
			L("พิมพ์ชื่อ MailAssist แล้วกด Generate password", "Type MailAssist as the name and press Generate password."),
			L("คัดลอกรหัสที่แสดง", "Copy the password shown."),
			last,
		], L("Yahoo ไม่เปิดให้บางบัญชีสร้างรหัสนี้ ถ้าไม่พบตัวเลือก ลองเปิดการยืนยันแบบ 2 ขั้นตอนก่อน",
			"Yahoo does not offer this to every account. If the choice is missing, try turning on two-step verification first."), [(open_, _APP["yahoo"])])
	if provider == "icloud":
		return _steps(why, [
			L("บัญชี Apple ต้องเปิดการตรวจสอบสิทธิ์สองปัจจัยไว้", "Two-factor authentication must be on for your Apple Account."),
			L("กดปุ่มเปิดหน้าเว็บ แล้วลงชื่อเข้าใช้บัญชี Apple", "Press Open the web page and sign in to your Apple Account."),
			L("ในหัวข้อ Sign-In and Security เลือก App-Specific Passwords", "In Sign-In and Security choose App-Specific Passwords."),
			L("เลือก Generate an app-specific password แล้วพิมพ์ชื่อ MailAssist", "Choose Generate an app-specific password and type MailAssist."),
			L("คัดลอกรหัสที่แสดง รวมเครื่องหมายขีด", "Copy the password shown, including the hyphens."),
			last,
		], L("ถ้าเปลี่ยนรหัสผ่านบัญชี Apple ภายหลัง ต้องสร้างรหัสนี้ใหม่", "If you change your Apple Account password later, make a new app-specific password."), [(open_, _APP["icloud"])])
	if auth == "google":
		return _steps(L("วิธีนี้ลงชื่อเข้าใช้ในเบราว์เซอร์ MailAssist ไม่เห็นรหัสผ่านของคุณ แต่ต้องมี Client ID ซึ่งสร้างครั้งเดียวแล้วใช้ได้กับทุกบัญชี ถ้าเคยใส่ Client ID ใน DriveAssist ให้ทำข้อ 2 แล้วข้ามไปข้อ 6",
			"You sign in with your browser, so MailAssist never sees your password. It needs a Client ID, made once for all your accounts. If DriveAssist already has one, do step 2 and go to step 6."), [
			L("กดปุ่มหน้า Google Cloud แล้วสร้างโปรเจกต์ใหม่ หรือเลือกโปรเจกต์เดิม", "Press the Google Cloud button and create a project, or choose the one you have."),
			L("กดปุ่มหน้า Gmail API แล้วกด Enable ในโปรเจกต์เดียวกัน", "Press the Gmail API button and press Enable in the same project."),
			L("กดปุ่มหน้า Clients ถ้าขึ้นว่ายังไม่ได้ตั้งค่า ให้กด Get started แล้วกรอกชื่อแอปและอีเมล ช่อง Audience: บัญชีองค์กรเลือก Internal บัญชีส่วนตัวเลือก External",
				"Press the Clients button. If it is not configured yet, press Get started and enter an app name and e-mail. For Audience choose Internal for an organisation, or External for a personal account."),
			L("กด Create client เลือก Application type เป็น Desktop app ตั้งชื่อ MailAssist แล้วกด Create", "Press Create client, choose the application type Desktop app, name it MailAssist and press Create."),
			L("ดาวน์โหลดไฟล์ JSON แล้วกลับมากดปุ่มเลือกไฟล์ JSON จาก Google", "Download the JSON file, come back and press Choose the Google JSON file."),
			L("ถ้ามี Client ID ใน DriveAssist แล้ว กดปุ่มใช้ Client ID จาก DriveAssist แทนข้อ 3 ถึง 5", "If DriveAssist has a Client ID, press Use the Client ID from DriveAssist instead of steps 3 to 5."),
			L("กดลงชื่อเข้าใช้ในเบราว์เซอร์ เลือกบัญชีให้ตรง แล้วอนุญาตทุกสิทธิ์", "Press Sign in with the browser, choose the right account and allow every permission."),
			L("กลับมาที่หน้าต่างนี้ แล้วกดปุ่มทดสอบและบันทึก", "Come back to this window and press Test and save."),
		], L("ถ้า Audience เป็น External และยังอยู่ในสถานะ Testing ต้องเพิ่มอีเมลของคุณใน Test users และต้องลงชื่อเข้าใช้ใหม่ทุก 7 วัน ถ้าเป็นบัญชีองค์กร ผู้ดูแลอาจต้องเปิด IMAP หรืออนุญาตแอปก่อน",
			"If Audience is External and still in Testing, add your address to Test users; you must then sign in again every 7 days. In an organisation the administrator may have to turn on IMAP or allow the app."),
			[(L("หน้า &Google Cloud", "&Google Cloud page"), "https://console.cloud.google.com/projectcreate"),
				(L("หน้า Gmail &API", "Gmail &API page"), "https://console.cloud.google.com/apis/library/gmail.googleapis.com"),
				(L("หน้า C&lients", "C&lients page"), "https://console.cloud.google.com/auth/clients")])
	if provider == "microsoft":
		return _steps(L("วิธีนี้ลงชื่อเข้าใช้ในเบราว์เซอร์ MailAssist ไม่เห็นรหัสผ่านของคุณ แต่ต้องมี Client ID ซึ่งสร้างครั้งเดียวแล้วใช้ได้กับทุกบัญชี Microsoft ถ้าองค์กรหรือคนที่ช่วยคุณมี Client ID ให้แล้ว ข้ามไปข้อ 5",
			"You sign in with your browser, so MailAssist never sees your password. It needs a Client ID, made once for all your Microsoft accounts. If your organisation or a helper gave you one, go to step 5."), [
			L("กดปุ่มเปิดหน้าเว็บ แล้วเลือก App registrations จากนั้นเลือก New registration ต้องใช้บัญชีที่มี directory ขององค์กรหรือของ Azure",
				"Press Open the web page, choose App registrations, then New registration. The account needs an organisation or Azure directory."),
			L("ตั้งชื่อ MailAssist ที่ Supported account types เลือกแบบที่รวมทั้งบัญชีองค์กรทุกแห่งและบัญชี Microsoft ส่วนตัว",
				"Name it MailAssist. For Supported account types choose the one that includes any organisation and personal Microsoft accounts."),
			L("ที่ Redirect URI เลือก Public client/native แล้วพิมพ์ http://localhost จากนั้นกด Register", "For Redirect URI choose Public client/native, type http://localhost and press Register."),
			L("คัดลอก Application (client) ID", "Copy the Application (client) ID."),
			L("กลับมาวางในช่อง Client ID ไม่ต้องใช้ Client Secret", "Come back and paste it into the Client ID box. No client secret is needed."),
			L("กดลงชื่อเข้าใช้ในเบราว์เซอร์ เลือกบัญชีให้ตรง แล้วอนุญาต", "Press Sign in with the browser, choose the right account and accept."),
			L("กลับมาที่หน้าต่างนี้ แล้วกดปุ่มทดสอบและบันทึก", "Come back to this window and press Test and save."),
		], L("ถ้าขึ้นว่าต้องให้ผู้ดูแลระบบอนุมัติ ให้ติดต่อฝ่ายไอทีขององค์กร", "If it says that an administrator must approve, contact your organisation's IT department."),
			[(open_, "https://entra.microsoft.com")])
	return _steps(L("ใช้กับอีเมลของบริษัท โรงเรียน หรือโฮสติ้ง", "For mail of a company, school or web host."), [
		L("ลองเข้าเว็บเมลด้วยอีเมลและรหัสผ่านก่อน เพื่อให้แน่ใจว่ารหัสผ่านถูกต้อง", "First sign in to webmail to be sure that the password is right."),
		L("ใส่รหัสผ่านเดียวกันในหน้าต่างนี้ ถ้าเปิดการยืนยันสองขั้นตอนไว้ ให้ใช้รหัสผ่านสำหรับแอป", "Type the same password here. With two-step sign-in, use an app password."),
		L("ตรวจชื่อเซิร์ฟเวอร์และพอร์ต ค่าที่พบบ่อยคือ IMAP พอร์ต 993 แบบ SSL/TLS และ SMTP พอร์ต 465 แบบ SSL/TLS หรือ 587 แบบ STARTTLS",
			"Check the servers and ports. Usual values: IMAP port 993 with SSL/TLS, and SMTP port 465 with SSL/TLS or 587 with STARTTLS."),
		L("กดปุ่มทดสอบและบันทึก", "Press Test and save."),
	], L("ถ้าไม่ทราบชื่อเซิร์ฟเวอร์ ถามผู้ดูแลอีเมลว่า ขอชื่อเซิร์ฟเวอร์ IMAP และ SMTP พอร์ต และชื่อผู้ใช้ อย่ากดทดสอบซ้ำหลายครั้งติดกัน เพราะบางเซิร์ฟเวอร์จะล็อกบัญชีชั่วคราว",
		"If you do not know the servers, ask your mail administrator for the IMAP and SMTP server names, ports and user name. Do not test many times in a row: some servers lock the account for a while."), [])


def _steps(intro, steps, end, pages):
	lines = [intro, ""] + ["%d. %s" % (n, s) for n, s in enumerate(steps, 1)] + ["", L("หมายเหตุ: ", "Note: ") + end]
	return "\n".join(lines), pages


class GuideDialog(wx.Dialog):
	def __init__(self, parent, name, provider, auth):
		super().__init__(parent, title=L("วิธีตั้งค่า %s", "How to set up %s") % name, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		content, self.pages = guide(provider, auth)
		main = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, sizer=main)
		self.text = helper.addLabeledControl(L("&ขั้นตอน:", "&Steps:"), wx.TextCtrl, value=content,
			style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, size=(680, 340))
		buttons = guiHelper.ButtonHelper(wx.HORIZONTAL)
		for label, url in self.pages:
			b = buttons.addButton(self, label=label)
			b.Bind(wx.EVT_BUTTON, lambda e, url=url: self.open(url))
		buttons.addButton(self, id=wx.ID_CANCEL, label=L("ปิด", "Close"))
		helper.addItem(buttons)
		self.SetEscapeId(wx.ID_CANCEL)
		self.SetSizerAndFit(main)
		self.CentreOnScreen()
		self.text.SetInsertionPoint(0)
		self.text.SetFocus()

	def open(self, url):
		webbrowser.open(url)
		feedback.say(L("เปิดหน้าเว็บในเบราว์เซอร์แล้ว ขั้นตอนยังอยู่ในหน้าต่างนี้", "The page is open in your browser. The steps stay in this window"))


def show(parent, name, provider, auth):
	feedback.modal(GuideDialog(parent, name, provider, auth))
