# MailAssist - sending
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

import base64

from ..lib import smtplib
from .errors import MailError
from .imap import TIMEOUT, networkError, sslContext


def connect(account, credentials):
	host, port, security = account["smtp"]
	try:
		# The default greeting is the computer's name: private, and invalid when it is Thai
		if security == "ssl":
			s = smtplib.SMTP_SSL(host, int(port), local_hostname="[127.0.0.1]", timeout=TIMEOUT, context=sslContext())
		else:
			s = smtplib.SMTP(host, int(port), local_hostname="[127.0.0.1]", timeout=TIMEOUT)
			s.starttls(context=sslContext())
		s.ehlo()
	except smtplib.SMTPException as e:
		raise MailError("network", str(e))
	except OSError as e:
		raise networkError(e)
	try:
		_login(s, account["username"], *credentials)
	except BaseException:
		s.close()
		raise
	return s


def _login(s, user, kind, secret):
	try:
		if kind == "token":
			blob = base64.b64encode(("user=%s\x01auth=Bearer %s\x01\x01" % (user, secret)).encode("utf-8")).decode("ascii")
			code, text = s.docmd("AUTH", "XOAUTH2 " + blob)
			if code == 334:
				code, text = s.docmd("")
			if code != 235:
				raise smtplib.SMTPAuthenticationError(code, text)
		else:
			s.login(user, secret)
	except smtplib.SMTPAuthenticationError as e:
		text = _text(e.smtp_error)
		if "5.7.139" in text or "SmtpClientAuthentication" in text:
			raise MailError("smtp_disabled", text)
		if 400 <= e.smtp_code < 500:
			raise MailError("network", text)
		raise MailError("auth", text)
	except UnicodeEncodeError:
		raise MailError("auth", "non-ASCII password")
	except smtplib.SMTPNotSupportedError as e:
		raise MailError("server", str(e))
	except smtplib.SMTPException as e:
		raise MailError("network", str(e))
	except OSError as e:
		raise networkError(e)


def _text(value):
	return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def send(account, credentials, recipients, data):
	"""data: complete message without Bcc. Returns {refused address: reason}.

	MailError 'unsure' means the connection broke while the message was being handed over: it may
	or may not have been sent, so it must never be repeated automatically."""
	s = connect(account, credentials)
	try:
		refused = {}
		try:
			options = ["SMTPUTF8"] if s.has_extn("smtputf8") and not all(r.isascii() for r in recipients) else []
			s.ehlo_or_helo_if_needed()
			code, text = s.mail(account["email"], options)
			if code != 250:
				raise MailError("rejected", _text(text))
			for r in recipients:
				code, text = s.rcpt(r)
				if code not in (250, 251):
					refused[r] = "%d %s" % (code, _text(text))
			if len(refused) == len(recipients):
				raise MailError("rejected", "; ".join("%s: %s" % x for x in refused.items()))
		except smtplib.SMTPException as e:
			raise MailError("network", str(e))
		except OSError as e:
			raise networkError(e)
		try:
			code, text = s.data(data)
		except smtplib.SMTPDataError as e:
			raise MailError("rejected", _text(e.smtp_error))
		except (smtplib.SMTPException, OSError) as e:
			raise MailError("unsure", str(e))
		if code != 250:
			raise MailError("rejected", "%d %s" % (code, _text(text)))
		return refused
	finally:
		try:
			s.quit()
		except Exception:
			s.close()
