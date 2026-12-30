# MailAssist - encrypted local files
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

"""Everything MailAssist writes (accounts, offline mail, drafts, outbox) is encrypted with
Windows DPAPI, so only the same Windows user on the same computer can read it.

The files live in %LOCALAPPDATA%\\MailAssist and not in NVDA's configuration folder, because
NVDA copies its configuration folder to the sign-in screen when the user asks it to."""

import ctypes
import json
import os
import threading


class _Blob(ctypes.Structure):
	_fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def _crypt(name, data):
	fn = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
	fn.argtypes = [
		ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
		ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob),
	]
	fn.restype = ctypes.c_int
	free = ctypes.WinDLL("kernel32").LocalFree
	free.argtypes = [ctypes.c_void_p]
	free.restype = ctypes.c_void_p
	buf = ctypes.create_string_buffer(data, len(data) or 1)
	src = _Blob(len(data), ctypes.cast(buf, ctypes.c_void_p))
	out = _Blob()
	if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):
		raise ctypes.WinError(ctypes.get_last_error())
	try:
		return ctypes.string_at(out.pbData, out.cbData)
	finally:
		free(out.pbData)


def protect(data):
	if os.name != "nt":  # test suite only
		return b"TEST" + bytes(b ^ 0x5A for b in data)
	return _crypt("CryptProtectData", data)


def unprotect(data):
	if os.name != "nt":
		if data[:4] != b"TEST":
			raise ValueError("not protected")
		return bytes(b ^ 0x5A for b in data[4:])
	return _crypt("CryptUnprotectData", data)


def defaultDir():
	base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
	return os.path.join(base, "MailAssist")


def writeBytes(path, data):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	tmp = "%s.%d.tmp" % (path, threading.get_ident())
	with open(tmp, "wb") as f:
		f.write(protect(data))
	os.replace(tmp, path)


def readBytes(path):
	with open(path, "rb") as f:
		return unprotect(f.read())


def writeJson(path, obj):
	writeBytes(path, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def readJson(path, default):
	"""A damaged or foreign file is set aside, never overwritten silently."""
	try:
		return json.loads(readBytes(path).decode("utf-8"))
	except FileNotFoundError:
		return default
	except (OSError, ValueError):
		try:
			os.replace(path, path + ".bad")
		except OSError:
			pass
		return default
