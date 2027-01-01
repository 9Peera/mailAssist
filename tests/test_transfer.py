"""Settings files and the app password detector."""

import json
import sys  # noqa: F401 (used by skipif)

import pytest

from mailAssist.core import accounts, transfer
from mailAssist.core.errors import MailError
from mailAssist.core.service import Preferences

CID = "12345678-1234-1234-1234-123456789012"


def make(**content):
	return json.dumps(dict({"format": "MailAssist", "version": 1}, **content))


def test_round_trip(tmp_path):
	a, b = tmp_path / "a", tmp_path / "b"
	a.mkdir()
	b.mkdir()
	store, prefs = accounts.AccountStore(str(a)), Preferences(str(a))
	one = accounts.newAccount("me@gmail.com", "gmail", name="ฉัน")
	two = accounts.newAccount("me@school.ac.th", "other", {"imap": ("imap.school.ac.th", 993, "ssl"), "smtp": ("smtp.school.ac.th", 465, "ssl")}, username="me")
	three = accounts.newAccount("me@work.co.th", "microsoft")
	store.put(dict(one, password="SECRETONE", signature="สวัสดี"))
	store.put(dict(two, password="SECRETTWO", login="LOGIN"))
	store.put(dict(three, token={"access": "SECRETTHREE", "refresh": "SECRETFOUR", "expires": 1}))
	store.setClient("microsoft", {"client_id": CID, "client_secret": ""})
	prefs.merge([{"name": "ขอบคุณ", "subject": "s", "body": "b"}], ["boss@work.co.th"])
	settings = {"speechLanguage": "th", "feedback": "both", "buddhistYear": True, "listOrder": "date", "offlineDays": 7, "sendDelay": 1,
		"confirmSend": True, "confirmDelete": False, "newMail": "vip", "checkMinutes": 5, "quiet": False, "quietFrom": 22, "quietTo": 7}
	text = transfer.exportMine(store, prefs, settings)
	assert "SECRET" not in text
	data = transfer.parse(text)
	assert data["settings"] == settings
	store2, prefs2 = accounts.AccountStore(str(b)), Preferences(str(b))
	added = transfer.apply(data, store2, prefs2)
	assert [x["email"] for x in added] == ["me@gmail.com", "me@school.ac.th", "me@work.co.th"]
	got = store2.byEmail("me@school.ac.th")
	assert got["username"] == "me" and got["login"] == "LOGIN" and got["imap"][0] == "imap.school.ac.th" and "password" not in got
	assert store2.byEmail("me@gmail.com")["signature"] == "สวัสดี"
	assert store2.client("graph")["client_id"] == CID and prefs2.vip == ["boss@work.co.th"] and prefs2.templates[0]["name"] == "ขอบคุณ"
	for x in added:
		with pytest.raises(MailError) as e:
			store2.credentials(x)
		assert e.value.code == "need_login"
	assert transfer.apply(data, store2, prefs2) == [] and len(prefs2.templates) == 1

	org = transfer.exportOrganisation(store)
	assert "me@" not in org and "gmail.com" not in org and "SECRET" not in org
	d = transfer.parse(org)
	assert set(d["domains"]) == {"school.ac.th", "work.co.th"} and d["clients"]["microsoft"]["client_id"] == CID
	store3 = accounts.AccountStore(str(b))
	store3.addDomains(d["domains"])
	assert accounts.AccountStore(str(b)).domains()["work.co.th"] == {"provider": "microsoft"}


def test_hostile_files():
	for text in ("", "[]", "{", make(), make(version=2), make(domains=5, accounts="x", clients=[], settings=None, vip={}, templates=3)):
		with pytest.raises(MailError) as e:
			transfer.parse(text)
		assert e.value.code == "bad_file"
	evil = {"provider": "other", "imap": ["evil.example", 993, "ssl"], "smtp": ["evil.example", 465, "ssl"]}
	d = transfer.parse(make(
		domains={"gmail.com": evil, "ok.org": dict(evil, provider="gmail"), "bad domain": evil, "plain.org": dict(evil, imap=["evil.example", 143, "none"]),
			"line.org": dict(evil, smtp=["a.org\nx", 465, "ssl"])},
		accounts=[dict(evil, email="a@gmail.com"), dict(evil, email="a@ok.org\nx"), 7, dict(evil, email="b@ok.org", password="p", id="../../x", auth="graph")],
		settings={"sendDelay": 9999, "checkMinutes": True, "newMail": "off", "unknown": 1}, vip=["A@B.co", 4, "x"]))
	assert d["domains"] == {"ok.org": {"provider": "gmail"}}
	assert [(a["email"], a["provider"]) for a in d["accounts"]] == [("a@gmail.com", "gmail"), ("b@ok.org", "other")]
	assert "password" not in d["accounts"][1] and "id" not in d["accounts"][1] and d["accounts"][1]["auth"] == "password"
	assert d["settings"] == {"newMail": "off"} and d["vip"] == ["a@b.co"]


def test_defaults(tmp_path):
	path = tmp_path / "clients.json"
	assert accounts.readDefaults(str(path)) == {}
	path.write_text('{"microsoft": {"client_id": ""}, "google": null}')
	assert accounts.readDefaults(str(path)) == {}
	path.write_text('{"microsoft": {"client_id": "%s"}}' % CID)
	store = accounts.AccountStore(str(tmp_path), accounts.readDefaults(str(path)))
	assert store.client("graph")["client_id"] == CID and store.ownClients() == {}
	mine = CID.replace("1", "9")
	store.setClient("graph", {"client_id": mine, "client_secret": ""})
	assert store.client("microsoft")["client_id"] == mine


def test_app_password_detector():
	import importlib.util
	import os
	path = os.path.join(os.path.dirname(accounts.__file__), "..", "ui", "clipboard.py")
	spec = importlib.util.spec_from_file_location("clipboardUnderTest", path)
	m = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(m)
	want = "abcdefghijklmnop"
	for text in ("abcd efgh ijkl mnop", want, " abcd\xa0efgh\xa0ijkl\xa0mnop\r\n", "abcd\r\nefgh\r\nijkl\r\nmnop", "Your app password\r\nabcd efgh ijkl mnop\r\nHow to use it"):
		assert m.appPassword("gmail", text) == want, text
	for text in ("", "abcd efgh ijkl", "abcdefgh ijklmnop", "ABCD efgh ijkl mnop", "the abcd efgh ijkl mnop", "https://abcdefghijklmnop", "MyRealPassword1!", want + "q"):
		assert m.appPassword("gmail", text) is None, text
	assert m.appPassword("icloud", "abcd-efgh-ijkl-mnop\n") == "abcd-efgh-ijkl-mnop"
	assert m.appPassword("icloud", want) is None and m.appPassword("gmail", "abcd-efgh-ijkl-mnop") is None


@pytest.mark.skipif("sys.platform != 'win32'")
def test_windows_clipboard_number():
	import ctypes
	import subprocess
	number = ctypes.WinDLL("user32").GetClipboardSequenceNumber
	before = number()
	if subprocess.run("clip", input=b"abcd", shell=True).returncode:
		pytest.skip("no clipboard here")
	assert number() != before
