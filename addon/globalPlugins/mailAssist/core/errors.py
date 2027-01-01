# MailAssist - errors
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2


class MailError(Exception):
	"""code is stable and is turned into Thai or English text by the user interface.

	Codes: network, certificate, auth, need_login, imap_disabled, smtp_disabled, admin_consent,
	server, rejected, gone, no_folder, no_mailbox, too_large, cancelled, timeout, no_client, bad_client,
	bad_file, no_domain, unsupported, more_consent, api_off, unsure, unexpected"""

	def __init__(self, code, detail=""):
		super().__init__("%s: %s" % (code, detail) if detail else code)
		self.code = code
		self.detail = detail
