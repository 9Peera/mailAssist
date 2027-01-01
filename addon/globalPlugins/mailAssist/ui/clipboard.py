# MailAssist - clipboard, used only while the sign-in window waits for an app password
# Copyright (C) 2027 Peera Pilarit
# Released under GPL 2

import ctypes
import os
import re


def sequence():
	"""A number that changes whenever something is copied. Reading it does not open the clipboard."""
	return ctypes.WinDLL("user32").GetClipboardSequenceNumber() if os.name == "nt" else 0


def text():
	"""The copied text, '' when it is not text, or None when another program has the clipboard open."""
	import winUser
	try:
		with winUser.openClipboard():
			try:
				return winUser.getClipboardData(winUser.CF_UNICODETEXT)
			except OSError:
				return ""
	except OSError:
		return None


def clear():
	import winUser
	try:
		with winUser.openClipboard():
			winUser.emptyClipboard()
		return True
	except OSError:
		return False


_LETTERS = re.compile(r"([a-z]{4})([ \xa0]?)([a-z]{4})\2([a-z]{4})\2([a-z]{4})")
_APPLE = re.compile(r"[a-z]{4}(-[a-z]{4}){3}")


def appPassword(provider, copied):
	"""The app password in copied text, or None. It must be alone on its line, or its groups on one line each."""
	copied = copied[:2000]
	for line in [" ".join(copied.split())] + copied.splitlines():
		line = line.strip(" \xa0\t")
		if provider == "icloud":
			if _APPLE.fullmatch(line):
				return line
		elif _LETTERS.fullmatch(line):
			return re.sub(r"[ \xa0]", "", line)
	return None
