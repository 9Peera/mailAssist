# MailAssist - speech, earcons and dialogs
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import os

import gui
import nvwave
import ui
import wx
from gui.message import MessageDialog, ReturnCode, displayDialogAsModal
from logHandler import log

from .lang import conf

SOUNDS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "sounds")


def play(name):
	if conf()["feedback"] == "speech":
		return
	path = os.path.join(SOUNDS, name + ".wav")
	if os.path.isfile(path):
		try:
			nvwave.playWaveFile(path, asynchronous=True)
		except Exception:
			log.debugWarning("MailAssist: cannot play %s" % name, exc_info=True)


def say(text):
	ui.message(text)


def notify(text, sound="success"):
	"""Status event: follows the user's feedback mode."""
	play(sound)
	if conf()["feedback"] != "earcon":
		ui.message(text)


def error(text):
	play("error")
	ui.message(text)


def ask(text, parent=None):
	return MessageDialog.ask(text, "MailAssist", parent) == ReturnCode.YES


def alert(text, parent=None):
	MessageDialog.alert(text, "MailAssist", parent)


def modal(dialog):
	"""Show a dialog modally, destroy it and return its result."""
	try:
		return displayDialogAsModal(dialog)
	finally:
		wx.CallAfter(lambda: dialog and dialog.Destroy())  # it may have gone with its parent


def show(dialog):
	gui.mainFrame.prePopup()
	dialog.Show()
	dialog.Raise()
	gui.mainFrame.postPopup()


class Busy:
	"""Says what is happening only when it takes longer than a moment."""

	def __init__(self, text, delay=900):
		self._timer = wx.CallLater(delay, say, text)

	def done(self):
		self._timer.Stop()


def key(evt):
	"""Key code that is the same under the Thai and English keyboard layouts."""
	code = evt.GetKeyCode()
	if os.name == "nt":
		raw = evt.GetRawKeyCode()  # Windows virtual key
		if 0x41 <= raw <= 0x5A:
			return raw
	if ord("a") <= code <= ord("z"):
		code -= 32
	return code


def mods(evt):
	return "".join(c for c, on in (("c", evt.ControlDown()), ("s", evt.ShiftDown()), ("a", evt.AltDown())) if on)
