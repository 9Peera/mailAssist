"""Drives the real windows under a virtual display, with NVDA's own guiHelper and gesture binding.

Needs wxPython, a display and the NVDA source: NVDA_SOURCE=/path/to/nvda/source"""
import importlib.util, os, sys, time, types

import pytest

NVDA = os.environ.get("NVDA_SOURCE", "")
wx = pytest.importorskip("wx")
if not os.path.isdir(NVDA) or not os.environ.get("DISPLAY"):
	pytest.skip("needs NVDA_SOURCE and a display", allow_module_level=True)

SPOKEN, ERRORS, ASKED, BROWSED, ANSWER = [], [], [], [], [True]
COPIED = []


def mod(name, **k):
	m = types.ModuleType(name)
	m.__dict__.update(k)
	sys.modules[name] = m
	return m


def loadFile(name, path):
	spec = importlib.util.spec_from_file_location(name, path)
	m = importlib.util.module_from_spec(spec)
	sys.modules[name] = m
	spec.loader.exec_module(m)
	return m


class Log:
	def __getattr__(self, name):
		return lambda *a, **k: ERRORS.append((name, a, sys.exc_info()[1])) if name in ("error", "warning", "exception") else None


class ReturnCode:
	YES = 1


class MessageDialog:
	@staticmethod
	def ask(text, caption, parent=None):
		ASKED.append(text)
		return 1 if ANSWER[0] else 0

	@staticmethod
	def alert(text, caption, parent=None):
		ASKED.append(text)


MODAL = []


def modal(dlg):
	return MODAL.pop(0)(dlg)


@pytest.fixture(scope="session")
def env():
	app = wx.App()
	frame = wx.Frame(None)
	frame.prePopup = frame.postPopup = lambda: None
	menu = wx.Menu()
	frame.sysTrayIcon = types.SimpleNamespace(toolsMenu=menu, Bind=lambda *a, **k: None)
	mod("logHandler", log=Log())
	mod("garbageHandler", TrackedObject=object)
	mod("inputCore", normalizeGestureIdentifier=lambda g: g.lower())
	mod("config", conf=type("C", (dict,), {"spec": {}})(mailAssist={
		"speechLanguage": "th", "feedback": "both", "buddhistYear": True, "listOrder": "sender", "offlineDays": 30, "sendDelay": 1,
		"confirmSend": True, "confirmDelete": False, "newMail": "speech", "checkMinutes": 5, "quiet": False, "quietFrom": 22, "quietTo": 7}))
	mod("languageHandler", getLanguage=lambda: "th")
	mod("ui", message=SPOKEN.append, browseableMessage=lambda *a, **k: BROWSED.append((a, k)))
	mod("api", copyToClip=COPIED.append)
	mod("nvwave", playWaveFile=lambda *a, **k: None)
	args = types.SimpleNamespace(secure=False, launcher=False, configPath="/nonexistent")
	mod("globalVars", appArgs=args)
	gui = mod("gui", mainFrame=frame, __path__=[])
	mod("gui.dpiScalingHelper", DpiScalingHelperMixinWithoutInit=object)
	gui.guiHelper = loadFile("gui.guiHelper", NVDA + "/gui/guiHelper.py")
	mod("gui.nvdaControls", CustomCheckListBox=wx.CheckListBox)
	mod("gui.message", MessageDialog=MessageDialog, ReturnCode=ReturnCode, displayDialogAsModal=modal)

	class SettingsPanel(wx.Panel):
		pass
	gui.settingsDialogs = mod("gui.settingsDialogs", SettingsPanel=SettingsPanel, NVDASettingsDialog=types.SimpleNamespace(categoryClasses=[]))
	base = loadFile("baseObject", NVDA + "/baseObject.py")
	mod("globalPluginHandler", GlobalPlugin=type("GlobalPlugin", (base.ScriptableObject,), {"terminate": lambda self: None}))
	src = open(NVDA + "/scriptHandler.py", encoding="utf-8").read()
	src = src[src.index("def script("):]
	m = mod("scriptHandler")
	from collections.abc import Iterator
	m.__dict__.update(types=types, Iterator=Iterator, log=Log())
	exec(src.split("\n\n\n")[0], m.__dict__)
	return app


def pump(cond, timeout=15):
	loop = wx.GetApp().GetTraits().CreateEventLoop()
	active = wx.EventLoopActivator(loop)
	end = time.time() + timeout
	while not cond():
		assert time.time() < end, ("timeout", SPOKEN[-5:], ERRORS)
		while loop.Pending():
			loop.Dispatch()
		loop.ProcessIdle()
		wx.GetApp().ProcessPendingEvents()
		time.sleep(0.01)
	del active


class Gesture:
	isModifier = False

	def __init__(self, vk, *ids, mods=()):
		self.vkCode, self.normalizedIdentifiers, self.modifiers = vk, ids, {(m, False) for m in mods}


@pytest.fixture
def plugin(env, tmp_path, monkeypatch, dovecot, smtpd):
	from test_core import PASSWORD, acct, raw
	from mailAssist.core import accounts, imap, storage
	c = imap.Connection(acct(dovecot), ("password", PASSWORD))
	for i in range(5):
		c.append("INBOX", None, raw(i, body="สวัสดีครับ\n\nOn Mon, Jan 1, 2026 at 1 A <a@b.co> wrote:\n> เก่า https://x.co/a",
			files=[("รูป.exe", "application/octet-stream", b"MZ")] if i == 4 else ()))
	c.close()
	monkeypatch.setattr(storage, "defaultDir", lambda: str(tmp_path))
	store = accounts.AccountStore(str(tmp_path))
	a = acct(dovecot, smtpd.port)
	store.put(a)
	import threading
	monkeypatch.setattr(accounts.AccountStore, "credentials", lambda self, acc, force=False, stored=True: ("password",
		PASSWORD if threading.current_thread().name.startswith("MailAssist-") else "secret"))
	for x in (SPOKEN, ERRORS, ASKED, BROWSED, MODAL):
		x.clear()
	ANSWER[0] = True
	spec = importlib.util.spec_from_file_location("mailAssist.plugin", os.path.join(sys.modules["mailAssist"].__path__[0], "__init__.py"))
	m = importlib.util.module_from_spec(spec)
	m.__package__ = "mailAssist"
	spec.loader.exec_module(m)
	p = m.GlobalPlugin()
	p.smtpd = smtpd
	yield p
	p.terminate()
	assert not [e for e in ERRORS if e[0] != "debug"], ERRORS


def layer(p, vk, *mods, ids=()):
	s = p.getScript(Gesture(0x4D, "kb:nvda+windows+m"))
	assert s.__name__ == "script_layer"
	s(None)
	g = Gesture(vk, *ids, mods=mods)
	p.getScript(g)(g)
	assert p.getScript(g) is None


def test_everything(plugin):
	from mailAssist.ui import composer, mailbox, reader
	from mailAssist.ui.mailbox import Mailbox
	p = plugin
	w = next(iter(p.service.workers.values()))
	pump(lambda: len(p.service.inbox()) == 5)
	layer(p, 0x49, ids=("kb:i",))
	pump(lambda: Mailbox.instance and len(Mailbox.instance.items) == 5)
	box = Mailbox.instance
	assert box.list.rows[0].startswith("ยังไม่อ่าน, ครู, ทดสอบ") and "วันนี้" in box.list.rows[0]
	assert "กล่องจดหมาย" in box.GetTitle() and box.folderChoice.GetCount() >= 6

	# Thai layout: only the physical key is known
	layer(p, 0x55, ids=("kb:ี",))
	assert "test@example.com ยังไม่อ่าน 5" in SPOKEN[-1]
	layer(p, 0x31, ids=("kb:1",))
	pump(lambda: SPOKEN[-1] == "สวัสดีครับ")
	layer(p, 0x51, ids=("kb:q",))
	assert "ไม่มีคำสั่ง" in SPOKEN[-1]

	i = next(n for n, e in enumerate(box.items) if e["att"])
	box.list.choose([i], i)
	entry = box.selected()
	box.openSelected()
	pump(lambda: box.readers and "\\Seen" in entry["flags"])
	r = next(iter(box.readers))
	text = r.text.GetValue()
	assert "จาก: ครู <kru@school.ac.th>" in text and "รูป.exe" in text and "ซ่อนข้อความเดิม" in text and "เก่า" not in text
	r.toggleQuoted()
	assert "> เก่า" in r.text.GetValue()
	files = []
	MODAL.append(lambda d: files.append(d) or d._run(d._first))
	reader.showAttachments(r, r.message)
	assert "อันตราย" in ASKED[-1]
	links = []
	MODAL.append(lambda d: links.append(d.list.GetString(0)))
	reader.showLinks(r, r.message)
	assert links == ["https://x.co/a"]

	# reply, undo, edit, send
	r.commands["c", ord("R")]()
	c = next(iter(composer.Composer.windows))
	assert c.to.GetValue() == "ครู <kru@school.ac.th>" and c.subject.GetValue().startswith("Re: ") and "> สวัสดีครับ" in c.body.GetValue()
	c.body.SetValue("ดูไฟล์แนบ\n" + c.body.GetValue())
	c.send()
	assert "ยังไม่ได้แนบไฟล์" in ASKED[-1] and "ถึง: ครู" in ASKED[-1]
	assert not composer.Composer.windows and p.service.drafts.list({i["draft"] for i in p.service.outbox.list()}) == []
	layer(p, 0x5A, ids=("kb:z",))
	pump(lambda: composer.Composer.windows)
	c = next(iter(composer.Composer.windows))
	assert c.body.GetValue().startswith("ดูไฟล์แนบ") and not p.service.outbox.list()
	c.body.SetValue("แก้แล้ว")
	c.send()
	pump(lambda: any(s.startswith("ส่งแล้ว") for s in SPOKEN))
	assert len(p.smtpd.got) == 1 and p.service.drafts.list() == []
	pump(lambda: "\\Answered" in w.cache.state("INBOX").entries[entry["uid"]]["flags"])

	# forward keeps the file through a saved draft
	box.forward(entry, r.message)
	c = next(iter(composer.Composer.windows))
	c.to.SetValue("a@x.com")
	c.Close()
	assert SPOKEN[-1] == "บันทึกร่างแล้ว"
	box.useFolder(mailbox.DRAFTS)
	assert len(box.items) == 1
	box.openSelected()
	c = next(iter(composer.Composer.windows))
	assert c.fileList.GetCount() == 1
	c.to.SetValue("a@x.com, ผิด")
	c.send()
	assert "ไม่ถูกต้อง" in SPOKEN[-1] and "ผิด" in SPOKEN[-1]
	c.to.SetValue("a@x.com")
	c.send()
	pump(lambda: len(p.smtpd.got) == 2)
	from mailAssist.core import mime
	assert mime.Message(p.smtpd.got[1][2]).attachments[0].data == b"MZ"

	# delete, flag, search
	box.useFolder("INBOX")
	pump(lambda: len(box.items) == 5)
	before = box.list.GetFirstSelected()
	box.withEntries(box.toggleFlag)
	pump(lambda: SPOKEN[-1] == "ติดดาวแล้ว")
	assert "ติดดาว" in box.list.rows[before]
	box.deleteSelected()
	pump(lambda: SPOKEN[-1] == "ย้ายไปถังขยะแล้ว")
	assert len(box.items) == 4
	box.undo()
	pump(lambda: SPOKEN[-1].startswith("เลิกทำแล้ว ย้าย"))
	assert len(box.items) == 5
	box.selectAll()
	box.withEntries(box.toggleRead)
	pump(lambda: "5 ฉบับ" in SPOKEN[-1] or "ฉบับ" in SPOKEN[-1] and "ทำเครื่องหมาย" in SPOKEN[-1])
	assert len(box.list.chosen()) == 5
	box.list.choose([1, 2, 3], 1)
	keep = box._key(box.items[4])
	box.deleteSelected()
	pump(lambda: SPOKEN[-1] == "ย้ายไปถังขยะแล้ว 3 ฉบับ")
	assert len(box.items) == 2 and keep in map(box._key, box.items)
	box.undo()
	pump(lambda: len(box.items) == 5)
	box.list.choose([0], 0)
	box.deleteSelected()
	pump(lambda: len(box.items) == 4)

	def ask(d):
		d.subject.SetValue("ทดสอบ 2")
		return wx.ID_OK
	MODAL.append(ask)
	box.search()
	pump(lambda: box.results is not None)
	assert len(box.items) == 1 and "พบ 1 ฉบับ" in SPOKEN[-1]
	box.leaveSearch()
	assert len(box.items) == 4
	layer(p, 0x48, ids=("kb:h",))
	pump(lambda: BROWSED)
	r.showHtml()
	assert "ข้อความธรรมดา" in SPOKEN[-1]
	r.step(1)
	r.Close()
	box.Close()
	assert Mailbox.instance is None


def test_extras(plugin, monkeypatch):
	import wx.adv
	from test_core import PASSWORD, acct
	from test_extras import ICS
	from mailAssist.core import accounts, imap, mime, server
	from mailAssist.ui import composer, extras
	from mailAssist.ui.mailbox import Mailbox
	p = plugin
	a = p.service.store.all()[0]
	c = imap.Connection(a, ("password", PASSWORD))
	c.append("INBOX", None, ("From: =?utf-8?B?4LiX4Li14Lih?= <x@evil.net>\r\nReply-To: a@gmail.com\r\nSubject: invite\r\nList-Unsubscribe: <mailto:u@list.com>\r\nMIME-Version: 1.0\r\n"
		"Content-Type: text/calendar; charset=utf-8; method=REQUEST\r\n\r\n" + ICS % ("20260715T100000", "20260715T113000")).encode())
	c.append("INBOX", None, "From: Bank <otp@bank.com>\r\nSubject: OTP\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nรหัส OTP คือ 482913".encode())
	c.close()
	layer(p, 0x43, ids=("kb:c",))
	pump(lambda: COPIED == ["482913"])
	assert SPOKEN[-1] == "คัดลอกรหัส 4 8 2 9 1 3 จาก Bank แล้ว"
	layer(p, 0x49, ids=("kb:i",))
	pump(lambda: Mailbox.instance and len(Mailbox.instance.items) == 7)
	box = Mailbox.instance
	i = next(n for n, e in enumerate(box.items) if e["subject"] == "invite")
	box.list.choose([i], i)
	box.openSelected()
	pump(lambda: box.readers)
	r = next(iter(box.readers))
	text = r.text.GetValue()
	assert text.startswith("ระวัง: ถ้าตอบ เมลจะไปที่อีเมลฟรี a@gmail.com") and "นัดหมาย: ประชุม, ครู" in text and "15 ก.ค. 2569" in text and "Ctrl+I" in text

	def choose(d):
		d.SetSelection(0)
		return wx.ID_OK
	MODAL.append(choose)
	r.commands["c", ord("I")]()
	pump(lambda: p.smtpd.got)
	assert p.smtpd.got[0][1] == ["boss@x.com"] and b"PARTSTAT=ACCEPTED" in b"".join(
		x.get_payload(decode=True) for x in __import__("email").message_from_bytes(p.smtpd.got[0][2]).walk() if x.get_content_type() == "text/calendar")
	r.commands["cs", ord("U")]()
	assert "น่าสงสัย" in ASKED[-1]
	pump(lambda: len(p.smtpd.got) == 2)
	assert p.smtpd.got[1][1] == ["u@list.com"]
	r.commands["cs", ord("P")]()
	assert "คนสำคัญ" in box.list.rows[i] and p.service.prefs.isVip("X@evil.net")
	r.commands["cs", ord("L")]()
	pump(lambda: "ไม่รองรับ" in SPOKEN[-1])
	r.Close()

	# important people only
	conf = sys.modules["config"].conf["mailAssist"]
	conf["newMail"] = "vip"
	e = dict(box.items[0], flags=[])
	SPOKEN.clear()
	p.onBackground(a["id"], {"new": [dict(e, **{"from": ["n", "no@x.com"]})]}, None)
	assert not SPOKEN
	p.onBackground(a["id"], {"new": [dict(e, **{"from": ["n", "x@evil.net"]})]}, None)
	assert SPOKEN
	conf["newMail"] = "speech"
	quiet = sys.modules[type(p).__module__] if type(p).__module__ in sys.modules else None
	fn = p.onBackground.__func__.__globals__["quietNow"]
	conf["quiet"] = True
	assert fn(23) and fn(3) and not fn(7) and not fn(12)
	conf["quietFrom"], conf["quietTo"] = 12, 14
	assert fn(12) and not fn(14)
	conf.update(quiet=False, quietFrom=22, quietTo=7)

	# templates; a sent message is remembered as a contact
	p.compose()
	w = next(iter(composer.Composer.windows))
	w.to.SetValue("ครูแดง <dang@x.com>")
	w.subject.SetValue("รายงาน")
	w.body.SetValue("เรียน {ชื่อ}")

	def saveTemplate(d):
		MODAL.insert(0, lambda t: t.SetValue("รายงานประจำ") or wx.ID_OK)
		d.save()
		return wx.ID_CANCEL
	MODAL.append(saveTemplate)
	w.template()
	w.body.SetValue("")

	def insert(d):
		assert d.list.GetString(0) == "รายงานประจำ"
		d.EndModal = lambda r: None
		d.insert()
		return wx.ID_OK
	MODAL.append(insert)
	w.template()
	assert w.body.GetValue() == "เรียน ครูแดง"
	w.send()
	pump(lambda: p.service.prefs.written.get("dang@x.com") == "ครูแดง")
	assert ("ครูแดง", "dang@x.com") in p.service.contacts() and ("ครูแดง", "dang@x.com") in p.service.known()

	# labels
	worker = box.worker
	saved = []
	monkeypatch.setattr(worker, "labels", lambda raw, uid, done: done((["งาน", "บ้าน"], ["บ้าน"]), None))
	monkeypatch.setattr(worker, "setLabels", lambda raw, uids, add, remove, done: saved.append((len(uids), add, remove)) or done(None, None))

	def check(d):
		assert d.list.IsChecked(1) and not d.list.IsChecked(0)
		d.list.Check(0, True)
		d.list.Check(1, False)
		d.new.SetValue("ใหม่")
		return wx.ID_OK
	MODAL.append(check)
	box.list.choose([0, 1], 0)
	box.withEntries(box.editLabels)
	assert saved == [(2, ["งาน", "ใหม่"], ["บ้าน"])]

	# server settings
	extras.autoReply(box, p, a)
	assert "Client ID" in ASKED[-1]
	state = {"on": False, "subject": "", "text": "", "contacts": False, "start": 0, "end": 0}
	made = []
	rule = {"id": "1", "when": {"from": "a@b.com"}, "folder": "F", "read": True, "archive": True}
	fakeApi = types.SimpleNamespace(getReply=lambda: state, setReply=state.update, rules=lambda: [rule], deleteRule=lambda i: made.append(i), addRule=lambda *x: made.append(x))
	monkeypatch.setattr(server, "available", lambda acc: True)
	monkeypatch.setattr(server, "open_", lambda acc, token: fakeApi)

	def reply(d):
		done = []
		d.EndModal = done.append
		d.on.SetValue(True)
		d.save()
		assert "ยังไม่ได้เขียนข้อความ" in SPOKEN[-1]
		d.text.SetValue("ลาพัก")
		d.period.SetValue(True)
		d.dates[0].SetValue(wx.DateTime.FromDMY(10, 0, 2027))
		d.dates[1].SetValue(wx.DateTime.FromDMY(9, 0, 2027))
		d.save()
		assert "วันสุดท้าย" in SPOKEN[-1]
		d.dates[1].SetValue(wx.DateTime.FromDMY(12, 0, 2027))
		d.save()
		pump(lambda: done)
		return wx.ID_OK
	MODAL.append(reply)
	extras.autoReply(box, p, a)
	pump(lambda: state["on"])
	assert state["end"] - state["start"] == 3 * 86400 - 60 and SPOKEN[-1] == "เปิดตอบกลับอัตโนมัติแล้ว"

	def rules(d):
		assert d.list.GetString(0) == "จาก a@b.com, ไปที่ F, ทำเครื่องหมายว่าอ่านแล้ว"
		d.delete()
		pump(lambda: made == ["1"] and SPOKEN[-1] == "ลบกฎแล้ว")
		return wx.ID_CANCEL
	MODAL.append(rules)
	extras.rules(box, p, a, [])
	pump(lambda: made and not MODAL)

	def new(d):
		d.EndModal = lambda r: None
		d.accept()
		assert "อย่างน้อยหนึ่งอย่าง" in SPOKEN[-1]
		d.folder.SetSelection(1)
		d.accept()
		return wx.ID_OK
	MODAL.append(new)
	extras.newRule(box, p, a, "x@y.com", worker.cache.folders())
	pump(lambda: len(made) == 2)
	assert made[1][0] == "x@y.com" and made[1][1]["role"] in ("", "archive", "trash") and made[1][2] is False
	labels = []
	monkeypatch.setattr(box, "PopupMenu", lambda m: labels.extend(x.GetItemLabel() for x in m.GetMenuItems()))
	box.menu()
	assert any("สร้างกฎ" in x for x in labels) and any("ตอบกลับอัตโนมัติ... (test@example.com)" in x for x in labels) and any("Ctrl+Shift+L" in x for x in labels)
	box.Close()


def test_two_accounts(plugin):
	from mailAssist.core import imap
	from mailAssist.ui.mailbox import ALL, Mailbox
	from test_core import PASSWORD, acct, raw
	p = plugin
	first = p.service.store.all()[0]
	second = dict(first, id="second", email="two@example.com")  # same server mailbox seen as another account
	p.service.store.put(second)
	p.service.start(second)
	pump(lambda: len(p.service.inbox()) == 10)
	p.showAll = True
	layer(p, 0x49, ids=("kb:i",))
	pump(lambda: Mailbox.instance and len(Mailbox.instance.items) == 10)
	box = Mailbox.instance
	assert box.unified and box.accountChoice.GetCount() == 3 and "ทุกบัญชี" in box.GetTitle()
	assert {r.rsplit(", ", 1)[1] for r in box.list.rows} == {"test@example.com", "two@example.com"}
	assert len({box._key(i) for i in box.items}) == 10

	def ask(d):
		assert d.gmail is None
		d.text.SetValue("สวัสดี")
		return wx.ID_OK
	MODAL.append(ask)
	box.search()
	pump(lambda: box.results)
	assert len(box.items) == 10 and {i["acc"] for i in box.items} == {first["id"], "second"}
	box.leaveSearch()

	# automatic check: spoken with the account name
	c = imap.Connection(first, ("password", PASSWORD))
	c.append("INBOX", None, raw(77, "ด่วน"))
	p.service.workers["second"].background()
	pump(lambda: any(s == "เมลใหม่จาก ครู: ด่วน 77, two@example.com" for s in SPOKEN))
	assert len(box.items) == 11
	c.append("INBOX", None, raw(78))
	c.append("INBOX", None, raw(79))
	c.close()
	p.service.workers["second"].background()
	pump(lambda: any(s.startswith("เมลใหม่ 2 ฉบับ จาก ครู") for s in SPOKEN))
	box.useAccount("second")
	assert not box.unified and box.worker.id == "second"
	box.useAccount(ALL)
	box.Close()


def test_accounts_and_settings(plugin, monkeypatch, tmp_path):
	from mailAssist.core import accounts, service
	from mailAssist.ui import accountsDialog as ad
	from mailAssist.ui.settings import MailAssistPanel
	p = plugin
	pump(lambda: p.service.inbox())
	ad.AccountsDialog.open(p)
	dlg = ad.AccountsDialog.instance
	assert "พร้อมใช้งาน" in dlg.list.GetString(0)
	tested = []
	monkeypatch.setattr(service, "testAccount", lambda a, c: tested.append((a, c)))

	def step1(d):
		d.email.SetValue("someone@gmail.com")
		d.onOk(None)
		return wx.ID_OK

	from mailAssist.ui import clipboard, signIn
	clip = {"n": 1, "text": "zzzz zzzz zzzz zzzz", "cleared": 0}
	monkeypatch.setattr(clipboard, "sequence", lambda: clip["n"])
	monkeypatch.setattr(clipboard, "text", lambda: clip["text"])
	monkeypatch.setattr(clipboard, "clear", lambda: clip.update(cleared=clip["cleared"] + 1))

	def quick(d):
		"""Only what is copied while the window is open is looked at; then Enter saves."""
		done = []
		d.EndModal = done.append
		assert isinstance(d, signIn.QuickDialog) and d.mode == "app" and "someone@gmail.com" in d.text.GetValue() and d.timer.IsRunning()
		d.go()
		assert "ยังไม่มีรหัส" in SPOKEN[-1]
		end = time.time() + 1
		pump(lambda: time.time() > end)
		assert d.password.GetValue() == ""
		clip.update(n=2, text="hello")
		pump(lambda: d._seen == 2)
		assert d.password.GetValue() == ""
		clip.update(n=3, text=None)  # busy: must be tried again
		end2 = time.time() + 1
		pump(lambda: time.time() > end2)
		clip["text"] = "abcd efgh ijkl mnop\r\n"
		pump(lambda: d.password.GetValue())
		assert "กด Enter" in SPOKEN[-1]
		d.go()
		pump(lambda: done)
		assert clip["cleared"] == 1 and not d.timer.IsRunning()
		return done[0]
	MODAL.extend([step1, quick])
	dlg.add()
	pump(lambda: len(p.service.store.all()) == 2)
	assert tested[0][0]["password"] == "abcdefghijklmnop"
	dlg.list.SetSelection(1)
	dlg.remove()
	tested.clear()

	def more(d):
		assert not d.password.GetValue()
		d.EndModal = lambda r: None
		d.leave(signIn.MORE)
		return signIn.MORE

	def step2(d):
		assert d.password.IsEnabled() and not d.clientId.IsEnabled()
		done = []
		d.EndModal = done.append
		d.save()
		assert "ยังไม่ได้ใส่รหัสผ่าน" in SPOKEN[-1]
		d.password.SetValue("abcd efgh ijkl mnop")
		d.save()
		pump(lambda: done)
		return done[0]
	monkeypatch.setattr(ad.AddressDialog, "EndModal", lambda s, r: None)
	MODAL.extend([step1, more, step2])
	dlg.add()
	pump(lambda: len(p.service.store.all()) == 2)
	assert tested[0][0]["password"] == "abcdefghijklmnop" and tested[0][0]["imap"][0] == "imap.gmail.com"

	def oauthOnly(d):
		assert d.auth() == "graph" and not hasattr(d, "password") and not hasattr(d, "secret")
		d.EndModal = lambda r: None
		d.save()
		assert "ลงชื่อเข้าใช้" in SPOKEN[-1]
		d.signIn()
		assert "Client ID" in SPOKEN[-1]
		d.cancel.set()
		return wx.ID_CANCEL
	MODAL.append(oauthOnly)
	dlg._edit(accounts.newAccount("x@hotmail.com", "microsoft"), True)

	from mailAssist.core.errors import MailError
	from mailAssist.lang import refusedText
	text = refusedText(accounts.newAccount("a@y.org", "other", {"imap": ("mail.y.org", 993, "ssl"), "smtp": ("mail.y.org", 465, "ssl")}),
		MailError("auth", "b'[AUTHENTICATIONFAILED] Invalid'"))
	assert "เซิร์ฟเวอร์ตอบว่า: [AUTHENTICATIONFAILED] Invalid\n" in text and "mail.y.org" in text and "โดเมน\\ชื่อ" in text
	assert "Google Workspace" in refusedText(accounts.newAccount("a@y.org", "other", {"imap": ("imap.gmail.com", 993, "ssl"), "smtp": ("x", 465, "ssl")}), MailError("auth"))
	assert "รหัสผ่านสำหรับแอป" in refusedText(accounts.newAccount("a@gmail.com", "gmail"), MailError("auth"))

	from mailAssist.core import providers
	from mailAssist.ui import setupGuide
	opened = []
	monkeypatch.setattr(setupGuide.webbrowser, "open", opened.append)
	for key, info in providers.PROVIDERS.items():
		for auth in info["auths"]:
			text, pages = setupGuide.guide(key, auth)
			assert "\n3. " in text and "ทดสอบและบันทึก" in text and all(u.startswith("https://") for _l, u in pages)
			assert ("รหัสผ่านสำหรับแอปคือ" in text) == (auth == "password" and key != "other")

	def realPassword(d):
		done, count = [], len(tested)
		d.EndModal = done.append
		d.password.SetValue("MyRealPassword1!")

		def steps(g):
			assert "apppasswords" in g.pages[0][1] and g.text.GetValue().count("\n") > 6
			g.open(g.pages[0][1])
			return wx.ID_CANCEL
		MODAL.append(steps)
		d.save()
		assert "ยังไม่ได้ส่งรหัสนี้" in ASKED[-1] and len(tested) == count and not done
		assert opened == ["https://myaccount.google.com/apppasswords"]

		def refuse(a, c):
			error = MailError("auth", "b'[ALERT] no'")
			error.part = "imap"
			raise error
		monkeypatch.setattr(service, "testAccount", refuse)
		d.password.SetValue("abcdefghijklmnop")
		shown = []
		MODAL.append(lambda g: shown.append(1))
		d.save()
		pump(lambda: shown)
		assert "เซิร์ฟเวอร์ตอบว่า: [ALERT] no" in ASKED[-1]
		return wx.ID_CANCEL
	MODAL.append(realPassword)
	dlg._edit(accounts.newAccount("new@gmail.com", "gmail"), True)

	# one button for browser sign-in, when a Client ID is known
	cid = "12345678-1234-1234-1234-123456789012"
	store = p.service.store
	monkeypatch.setattr(service, "testAccount", lambda a, c: tested.append((a, c)))
	ms = accounts.newAccount("x@hotmail.com", "microsoft")
	assert signIn.quickMode(store, ms) is None
	store._defaults = {"microsoft": {"client_id": cid, "client_secret": ""}}
	assert signIn.quickMode(store, ms) == "browser" and store.ownClients() == {}
	answers = [("other@hotmail.com", {"access": "t", "expires": 9e9}), ("X@hotmail.com", {"access": "t", "expires": 9e9})]
	monkeypatch.setattr(signIn.oauth, "signIn", lambda *a: answers.pop(0))

	def browser(d):
		done = []
		d.EndModal = done.append
		assert d.password is None and not d.timer.IsRunning()
		d.go()
		pump(lambda: not d.busy)
		assert "ไม่ใช่ x@hotmail.com" in ASKED[-1] and not done
		d.go()
		pump(lambda: done)
		return wx.ID_CANCEL if done[0] != wx.ID_OK else wx.ID_OK
	MODAL.append(browser)
	dlg._signIn(ms, True)
	assert store.byEmail("x@hotmail.com")["token"]["access"] == "t" and store.ownClients() == {}
	p.service.removeAccount(ms["id"])

	# an organisation's file: found without asking the internet, only a password is typed
	import json
	from mailAssist.core import transfer
	path = str(tmp_path / "org.json")
	with open(path, "w") as f:
		json.dump({"format": "MailAssist", "version": 1, "domains": {"school.ac.th": {"provider": "other", "imap": ["imap.school.ac.th", 993, "ssl"],
			"smtp": ["smtp.school.ac.th", 587, "starttls"]}}, "accounts": [{"email": "me@school.ac.th", "provider": "other",
			"imap": ["imap.school.ac.th", 993, "ssl"], "smtp": ["smtp.school.ac.th", 587, "starttls"]}], "settings": {"sendDelay": 5}}, f)
	monkeypatch.setattr(wx.FileDialog, "GetPath", lambda self: path)
	MODAL.append(lambda d: wx.ID_OK)
	dlg.importFile()
	assert "imap.school.ac.th" in ASKED[-1] and sys.modules["config"].conf["mailAssist"]["sendDelay"] == 5
	sys.modules["config"].conf["mailAssist"]["sendDelay"] = 1
	i = next(i for i, a in enumerate(dlg.accounts) if a["email"] == "me@school.ac.th")
	assert "ยังไม่ได้ลงชื่อเข้าใช้" in dlg.list.GetString(i)
	dlg.list.SetSelection(i)

	def server(d):
		done = []
		d.EndModal = done.append
		assert d.mode == "server" and "imap.school.ac.th" in d.text.GetValue()
		d.password.SetValue("pass word")
		d.go()
		pump(lambda: done)
		return done[0]
	MODAL.append(server)
	dlg.edit()
	assert store.byEmail("me@school.ac.th")["password"] == "pass word"
	MODAL.append(lambda d: wx.ID_OK)
	dlg.exportMine()
	text = open(path, encoding="utf-8").read()
	assert "me@school.ac.th" in text and "pass word" not in text and '"password":' not in text and '"token":' not in text
	MODAL.append(lambda d: wx.ID_OK)
	dlg.exportOrganisation()
	text = open(path, encoding="utf-8").read()
	assert "me@" not in text and "school.ac.th" in transfer.read(path)["domains"]
	p.service.removeAccount(store.byEmail("me@school.ac.th")["id"])

	def school(d):
		d.email.SetValue("you@school.ac.th")
		d.onOk(None)
		return wx.ID_OK

	def cancelled(d):
		assert d.mode == "server"
		return wx.ID_CANCEL
	MODAL.extend([school, cancelled])
	monkeypatch.setattr(providers, "discover", lambda e: 1 / 0)
	dlg.add()
	dlg.fill()

	def manual(d):
		d.password.SetValue("p")
		d.servers["imap"][1].SetValue("99999")
		d.save()
		assert "พอร์ตไม่ถูกต้อง" in SPOKEN[-1]
		return wx.ID_CANCEL
	MODAL.append(manual)
	dlg._edit(accounts.newAccount("x@y.org", "other", {"imap": ("a", 993, "ssl"), "smtp": ("a", 465, "ssl"), "guess": True}), True, True)
	dlg.list.SetSelection(1)
	dlg.remove()
	assert len(p.service.store.all()) == 1

	mod("buildVersion", version="2026.3.3")
	mod("addonHandler", getCodeAddon=lambda: types.SimpleNamespace(manifest={"version": "1.0.0"}))
	text = p.diagnostics()
	assert "provider=other auth=password" in text and "example.com" not in text and "localhost" not in text and "error=none certificate=" in text
	frame = wx.Frame(None)
	panel = MailAssistPanel(frame)
	panel.makeSettings(wx.BoxSizer(wx.VERTICAL))
	panel.days.SetSelection(0)
	panel.onSave()
	assert p.service.days == 0
	pump(lambda: len(p.service.inbox()) == 5)
	assert not [f for _d, _s, fs in os.walk(os.path.join(p.service.dir, "cache")) for f in fs]
	sys.modules["config"].conf["mailAssist"]["offlineDays"] = 30


def test_reply_all_and_links():
	from mailAssist.core import mime
	from mailAssist.ui import composer, reader
	m = mime.Message(b"From: a@x.com\r\nTo: Me@x.com, b@x.com\r\nCc: c@x.com, a@x.com\r\nSubject: RE: s\r\n\r\nhi")
	d = composer.replyData("1", m, True, ["me@x.com"], None)
	assert d["to"] == "a@x.com" and d["cc"] == "b@x.com, c@x.com" and d["subject"] == "RE: s"
	assert reader.misleading("https://bank.com/login", "https://evil.com") and reader.misleading("bank.com", "https://bank.com.evil.net")
	assert not reader.misleading("www.bank.com", "https://bank.com/x") and not reader.misleading("คลิกที่นี่", "https://e.com")
	h = reader.safeHtml("<img src='http://t.co/p' alt='โลโก้'><script>x</script><a href='javascript:1'>a</a><h1 style='x'>หัว</h1>")
	assert "img" not in h and "script" not in h and "<h1>หัว</h1>" in h and "โลโก้" in h
