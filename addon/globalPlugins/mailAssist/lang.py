# MailAssist - language and configuration helpers
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import datetime
import re
import time

import config
import languageHandler

SECTION = "mailAssist"
confspec = {
	"speechLanguage": "option('auto', 'th', 'en', default='auto')",
	"feedback": "option('both', 'speech', 'earcon', default='both')",
	"buddhistYear": "boolean(default=True)",
	# What is read first for each message in the list
	"listOrder": "option('sender', 'subject', 'date', default='sender')",
	# Days of inbox mail kept for offline reading; 0 = keep nothing on disk
	"offlineDays": "integer(default=30, min=0, max=365)",
	"sendDelay": "integer(default=10, min=0, max=120)",
	"confirmSend": "boolean(default=True)",
	"confirmDelete": "boolean(default=False)",
	# New mail found by the automatic check: speak who and what, only a sound, or nothing
	"newMail": "option('speech', 'sound', 'vip', 'off', default='speech')",
	"checkMinutes": "integer(default=5, min=1, max=60)",
	# No alerts between these hours
	"quiet": "boolean(default=False)",
	"quietFrom": "integer(default=22, min=0, max=23)",
	"quietTo": "integer(default=7, min=0, max=23)",
}


def registerConfig():
	config.conf.spec[SECTION] = confspec


def conf():
	return config.conf[SECTION]


def isThai():
	lang = conf()["speechLanguage"]
	if lang == "auto":
		return languageHandler.getLanguage().lower().startswith("th")
	return lang == "th"


def L(th, en):
	return th if isThai() else en


_TH = ("ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.")
_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def formatDate(stamp, full=False):
	if not stamp:
		return L("ไม่ทราบวันที่", "unknown date")
	try:
		t = time.localtime(stamp)
	except (OverflowError, OSError, ValueError):
		return L("ไม่ทราบวันที่", "unknown date")
	clock = "%d:%02d" % (t.tm_hour, t.tm_min)
	if not full:
		days = (datetime.date.today() - datetime.date(*t[:3])).days
		if days == 0:
			return L("วันนี้ ", "today ") + clock
		if days == 1:
			return L("เมื่อวาน ", "yesterday ") + clock
	if isThai():
		year = t.tm_year + (543 if conf()["buddhistYear"] else 0)
		return "%d %s %d %s" % (t.tm_mday, _TH[t.tm_mon - 1], year, clock)
	return "%d %s %d %s" % (t.tm_mday, _EN[t.tm_mon - 1], t.tm_year, clock)


def formatSize(n):
	if n < 1024:
		return L("%d ไบต์", "%d bytes") % n
	if n < 1048576:
		return "%d KB" % (n // 1024)
	return "%.1f MB" % (n / 1048576)


ROLE_NAMES = {
	"inbox": ("กล่องจดหมาย", "Inbox"), "sent": ("ส่งแล้ว", "Sent"), "drafts": ("ร่างบนเซิร์ฟเวอร์", "Drafts on the server"),
	"trash": ("ถังขยะ", "Trash"), "junk": ("สแปม", "Spam"), "all": ("จดหมายทั้งหมด", "All mail"),
	"archive": ("เก็บถาวร", "Archive"), "flagged": ("ติดดาว", "Starred"), "important": ("สำคัญ", "Important"),
}


def folderLabel(folder):
	names = ROLE_NAMES.get(folder["role"])
	return L(*names) if names else folder["name"]


def errorText(e):
	code = getattr(e, "code", "unexpected")
	detail = getattr(e, "detail", "") or ""
	texts = {
		"network": L("เชื่อมต่อเซิร์ฟเวอร์ไม่ได้ ตรวจอินเทอร์เน็ตหรือชื่อเซิร์ฟเวอร์", "Cannot reach the server. Check the internet connection or the server name"),
		"certificate": L("ใบรับรองความปลอดภัยของเซิร์ฟเวอร์ไม่ถูกต้อง MailAssist จึงไม่ส่งรหัสผ่านออกไป อาจเกิดจากโปรแกรมป้องกันไวรัสหรือเครือข่ายขององค์กรที่ตรวจการเชื่อมต่อ หรือชื่อเซิร์ฟเวอร์ไม่ตรง", "The server's security certificate is not valid, so MailAssist did not send your password. An antivirus program or company network that inspects connections, or a wrong server name, can cause this"),
		"auth": L("เซิร์ฟเวอร์ไม่รับชื่อผู้ใช้หรือรหัสผ่าน ถ้าเป็น Gmail, Yahoo หรือ iCloud ต้องใช้รหัสผ่านสำหรับแอป ไม่ใช่รหัสผ่านปกติ", "The server refused the user name or password. Gmail, Yahoo and iCloud need an app password, not your normal password"),
		"need_login": L("ต้องลงชื่อเข้าใช้ เปิดจัดการบัญชีแล้วกดแก้ไข", "You need to sign in. Open Manage accounts and press Edit"),
		"imap_disabled": L("บัญชีนี้ยังไม่ได้เปิด IMAP ให้เปิดในหน้าตั้งค่าของผู้ให้บริการก่อน", "IMAP is turned off for this account. Turn it on in the provider's settings first"),
		"smtp_disabled": L("องค์กรของบัญชีนี้ปิดการส่งเมลผ่าน SMTP อ่านเมลได้แต่ส่งไม่ได้ ต้องให้ผู้ดูแลระบบเปิดให้", "This organisation has turned off SMTP sending. You can read but not send until the administrator enables it"),
		"admin_consent": L("องค์กรของบัญชีนี้ต้องให้ผู้ดูแลระบบอนุมัติ MailAssist ก่อน", "Your organisation's administrator must approve MailAssist first"),
		"rejected": L("เซิร์ฟเวอร์ปฏิเสธคำขอ", "The server refused the request"),
		"server": L("เซิร์ฟเวอร์ตอบกลับผิดพลาด", "The server reported an error"),
		"gone": L("ไม่พบเมลฉบับนี้บนเซิร์ฟเวอร์แล้ว กด F5 เพื่อรีเฟรช", "This message is no longer on the server. Press F5 to refresh"),
		"unsupported": L("บัญชีนี้ไม่รองรับความสามารถนี้", "This account does not support this"),
		"more_consent": L("ต้องอนุญาตสิทธิ์เพิ่ม เปิดจัดการบัญชี กดแก้ไข แล้วลงชื่อเข้าใช้ใหม่หนึ่งครั้ง ถ้าเป็นบัญชีองค์กรอาจต้องให้ผู้ดูแลระบบอนุมัติ",
			"More permission is needed. Open Manage accounts, press Edit and sign in once more. In an organisation the administrator may have to approve"),
		"api_off": L("ยังไม่ได้เปิด Gmail API ในโปรเจกต์ Google Cloud ของ Client ID นี้", "The Gmail API is not enabled in the Google Cloud project of this Client ID"),
		"no_mailbox": L("บัญชี Microsoft นี้ไม่มีกล่องจดหมาย Outlook", "This Microsoft account has no Outlook mailbox"),
		"no_folder": L("บัญชีนี้ไม่มีโฟลเดอร์ที่ต้องใช้", "This account does not have the needed folder"),
		"same_folder": L("เมลอยู่ในโฟลเดอร์นี้อยู่แล้ว MailAssist รุ่นนี้ไม่ลบเมลถาวร", "The message is already in that folder. This version never deletes mail permanently"),
		"too_large": L("เมลมีขนาดใหญ่เกินที่ MailAssist หรือผู้ให้บริการรับได้", "The message is larger than MailAssist or the provider allows"),
		"cancelled": L("ยกเลิกแล้ว", "Cancelled"),
		"timeout": L("หมดเวลารอการลงชื่อเข้าใช้", "Sign-in timed out"),
		"bad_file": L("ไฟล์นี้ไม่ใช่ไฟล์ตั้งค่าของ MailAssist หรือเสียหาย", "This is not a MailAssist settings file, or it is damaged"),
		"no_domain": L("ยังไม่มีบัญชีขององค์กรให้สร้างไฟล์ บัญชีอย่าง gmail.com ไม่ต้องใช้ไฟล์นี้", "There is no organisation account to make a file from. Addresses such as gmail.com do not need one"),
		"no_client": L("ยังไม่ได้ใส่ Client ID หรือรูปแบบไม่ถูกต้อง", "The Client ID is missing or not valid"),
		"bad_client": L("Client ID หรือไฟล์ที่เลือกใช้ไม่ได้", "The Client ID or file cannot be used"),
		"unsure": L("การเชื่อมต่อขาดระหว่างส่ง เมลอาจส่งไปแล้วหรือยังไม่ได้ส่ง ตรวจโฟลเดอร์ส่งแล้วก่อนส่งซ้ำ", "The connection broke while sending. The message may or may not have been sent; check Sent before trying again"),
	}
	text = texts.get(code, L("เกิดข้อผิดพลาดที่ไม่คาดคิด", "Unexpected error"))
	if detail and code in ("rejected", "auth", "server", "unexpected", "no_folder", "smtp_disabled", "bad_client", "certificate"):
		text += ". " + serverReply(detail)
	return text


def serverReply(detail):
	"""The server's own words: b'[AUTHENTICATIONFAILED] Invalid' -> [AUTHENTICATIONFAILED] Invalid"""
	return re.sub(r"^b(['\"])(.*)\1$", r"\2", (detail or "").strip(), flags=re.S).strip()[:300]


def refusedText(account, error):
	"""Why a sign-in may have been refused, for this kind of account."""
	reply = serverReply(error.detail)
	host = account["imap"][0].lower()
	lines = [L("เซิร์ฟเวอร์ %s ไม่รับการลงชื่อเข้าใช้", "The server %s refused the sign-in") % account["imap"][0]]
	if reply:
		lines.append(L("เซิร์ฟเวอร์ตอบว่า: ", "The server said: ") + reply)
	lines.append(L("ชื่อผู้ใช้ที่ส่งไป: ", "User name sent: ") + account["username"])
	if account["provider"] in ("gmail", "yahoo", "icloud"):
		lines.append(L("บัญชีนี้ต้องใช้รหัสผ่านสำหรับแอปที่สร้างจากหน้าความปลอดภัยของบัญชี ไม่ใช่รหัสผ่านปกติ",
			"This account needs an app password made on its security page, not the normal password"))
		if account["provider"] != "yahoo":
			lines.append(L("ถ้าเปลี่ยนรหัสผ่านบัญชีหลังจากสร้าง ต้องสร้างรหัสผ่านสำหรับแอปใหม่", "If you changed the account's password since then, make a new app password"))
	elif host.endswith(("gmail.com", "googlemail.com", "office365.com", "outlook.com")):
		lines.append(L("เซิร์ฟเวอร์นี้ไม่รับรหัสผ่านสำหรับบัญชีองค์กร ให้เพิ่มบัญชีใหม่แล้วเลือกผู้ให้บริการเป็น Google Workspace หรือ Outlook.com / Microsoft 365",
			"This server does not accept passwords for organisation accounts. Add the account again and choose Google Workspace or Outlook.com / Microsoft 365"))
	else:
		lines.append(L("ลองตรวจตามนี้: 1. ใช้รหัสผ่านเดียวกันเข้าเว็บเมลได้หรือไม่ 2. ชื่อผู้ใช้อาจเป็นแบบอื่น เช่น เฉพาะส่วนหน้า @ หรือ โดเมน\\ชื่อ 3. ถ้าเปิดการยืนยันสองขั้นตอนไว้ ต้องใช้รหัสผ่านสำหรับแอป 4. ผู้ดูแลอาจปิด IMAP ไว้",
			"Check: 1. Does the same password work in webmail? 2. The user name may have another form, such as only the part before @, or domain\\name. 3. With two-step sign-in you need an app password. 4. The administrator may have turned IMAP off"))
	return "\n".join(lines)


def senderName(entry):
	return entry["from"][0] or entry["from"][1] or L("ไม่ทราบผู้ส่ง", "unknown sender")


def describe(entry, order=None, outgoing=False):
	flags = entry["flags"]
	person = senderName(entry)
	if outgoing and entry["to"]:
		person = L("ถึง ", "to ") + ", ".join(n or a for n, a in entry["to"][:3])
	parts = {
		"sender": person[:60],
		"subject": entry["subject"][:120] or L("ไม่มีหัวเรื่อง", "no subject"),
		"date": formatDate(entry["date"]),
	}
	order = order or conf()["listOrder"]
	out = [] if "\\Seen" in flags else [L("ยังไม่อ่าน", "unread")]
	out += [parts[order]] + [parts[k] for k in ("sender", "subject", "date") if k != order]
	if entry["att"]:
		out.append(L("มีไฟล์แนบ", "has attachment"))
	if "\\Flagged" in flags:
		out.append(L("ติดดาว", "starred"))
	if "\\Answered" in flags:
		out.append(L("ตอบแล้ว", "answered"))
	if "$Forwarded" in flags:
		out.append(L("ส่งต่อแล้ว", "forwarded"))
	return ", ".join(out)
