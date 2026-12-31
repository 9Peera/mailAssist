# MailAssist - OAuth 2.0 sign-in for Google and Microsoft
# Copyright (C) 2026 Peera Pilarit
# Released under GPL 2

"""Loopback flow with PKCE: the default browser shows the provider's own sign-in page and the
answer comes back to a small web server on this computer. MailAssist never sees the password."""

import base64
import hashlib
import http.server
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from .errors import MailError
from .imap import networkError, sslContext

LOGIN_TIMEOUT = 300
SERVICES = {
	"google": {
		"auth": "https://accounts.google.com/o/oauth2/v2/auth",
		"token": "https://oauth2.googleapis.com/token",
		"scope": "openid email https://mail.google.com/ https://www.googleapis.com/auth/gmail.settings.basic",
		"need": "https://mail.google.com/",
		"extra": {"access_type": "offline", "prompt": "consent"},
		"redirectHost": "127.0.0.1",
	},
	"microsoft": {
		"auth": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
		"token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
		"scope": "offline_access openid email profile "
			"https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send",
		"need": "https://outlook.office.com/IMAP.AccessAsUser.All",
		"extra": {"prompt": "select_account"},
		"redirectHost": "localhost",
	},
}
# Microsoft Graph: the way new Microsoft accounts work since 0.2. "microsoft" is IMAP, kept for accounts from 0.1
SERVICES["graph"] = dict(SERVICES["microsoft"], need="https://graph.microsoft.com/Mail.ReadWrite",
	scope="offline_access openid email profile https://graph.microsoft.com/User.Read "
		"https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send "
		"https://graph.microsoft.com/MailboxSettings.ReadWrite")

_PAGE = """<!DOCTYPE html><html lang="th"><head><meta charset="utf-8"><title>MailAssist</title></head>
<body><main><h1>%s</h1><p>%s</p><p lang="en">%s</p></main></body></html>"""
_OK = _PAGE % ("ลงชื่อเข้าใช้สำเร็จ", "ปิดหน้านี้แล้วกลับไปที่หน้าต่าง MailAssist ได้เลย",
	"Sign-in complete. Close this page and return to MailAssist.")
_FAIL = _PAGE % ("ลงชื่อเข้าใช้ไม่สำเร็จ", "ปิดหน้านี้แล้วกลับไปที่หน้าต่าง MailAssist",
	"Sign-in was not completed. Close this page and return to MailAssist.")


def validClient(service, client):
	cid = (client or {}).get("client_id", "")
	if service == "google":
		return cid.endswith(".apps.googleusercontent.com")
	parts = cid.split("-")
	return [len(p) for p in parts] == [8, 4, 4, 4, 12]


def readGoogleJson(path):
	try:
		with open(path, encoding="utf-8") as f:
			info = json.load(f)["installed"]
		client = {"client_id": info["client_id"], "client_secret": info.get("client_secret", "")}
	except (OSError, ValueError, KeyError, TypeError):
		raise MailError("bad_client")
	if not validClient("google", client):
		raise MailError("bad_client")
	return client


def _post(url, data, timeout=30):
	req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode("ascii"))
	try:
		with urllib.request.urlopen(req, timeout=timeout, context=sslContext()) as resp:
			return json.loads(resp.read())
	except urllib.error.HTTPError as e:
		try:
			info = json.loads(e.read())
		except ValueError:
			info = {}
		if e.code >= 500 or e.code == 429:
			raise MailError("network", "HTTP %d" % e.code)
		raise _oauthError(str(info.get("error", e.code)), str(info.get("error_description", "")))
	except urllib.error.URLError as e:
		raise networkError(e.reason if isinstance(e.reason, Exception) else e)
	except OSError as e:
		raise networkError(e)


def _oauthError(code, text=""):
	first = text.splitlines()[0] if text else ""
	if "AADSTS65001" in text or "AADSTS90094" in text or "AADSTS90095" in text or code == "consent_required":
		return MailError("admin_consent", first)
	if code in ("invalid_client", "unauthorized_client") or "AADSTS700016" in text:
		return MailError("bad_client", first)
	if code == "access_denied":
		return MailError("cancelled", first)
	if code in ("invalid_grant", "interaction_required"):
		return MailError("need_login", first)
	return MailError("server", ("%s %s" % (code, first)).strip())


def _b64url(data):
	return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _claims(token):
	# The token came straight from the provider over TLS, so its signature needs no separate check
	try:
		payload = token.split(".")[1]
		return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
	except (IndexError, ValueError):
		return {}


class _Handler(http.server.BaseHTTPRequestHandler):
	timeout = 10

	def do_GET(self):  # noqa: N802
		query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
		if query.get("state") != self.server.state or not ("code" in query or "error" in query):
			self.send_error(404)
			return
		self.server.result = query
		page = (_OK if "code" in query else _FAIL).encode("utf-8")
		self.send_response(200)
		self.send_header("Content-Type", "text/html; charset=utf-8")
		self.send_header("Content-Length", str(len(page)))
		self.end_headers()
		self.wfile.write(page)

	def log_message(self, *args):
		pass


def signIn(service, client, hint="", cancel=None, openBrowser=None, post=_post):
	"""Blocking; run it in a thread. Returns (email, token dict)."""
	info = SERVICES[service]
	if not validClient(service, client):
		raise MailError("no_client")
	verifier = _b64url(secrets.token_bytes(48))
	server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
	try:
		server.timeout = 0.5
		server.result = None
		server.state = secrets.token_urlsafe(24)
		redirect = "http://%s:%d" % (info["redirectHost"], server.server_address[1])
		params = dict(info["extra"], client_id=client["client_id"], redirect_uri=redirect, response_type="code",
			scope=info["scope"], state=server.state, code_challenge_method="S256",
			code_challenge=_b64url(hashlib.sha256(verifier.encode("ascii")).digest()))
		if hint:
			params["login_hint"] = hint
		(openBrowser or webbrowser.open)(info["auth"] + "?" + urllib.parse.urlencode(params))
		deadline = time.monotonic() + LOGIN_TIMEOUT
		while server.result is None:
			if cancel is not None and cancel.is_set():
				raise MailError("cancelled")
			if time.monotonic() > deadline:
				raise MailError("timeout")
			server.handle_request()
		result = server.result
	finally:
		server.server_close()
	if "error" in result:
		raise _oauthError(result["error"], result.get("error_description", ""))
	data = {"client_id": client["client_id"], "code": result["code"], "code_verifier": verifier,
		"redirect_uri": redirect, "grant_type": "authorization_code"}
	if client.get("client_secret"):
		data["client_secret"] = client["client_secret"]
	answer = post(info["token"], data)
	if not answer.get("refresh_token"):
		raise MailError("server", "no refresh token")
	granted = {s.replace("https://graph.microsoft.com/", "") for s in answer.get("scope", info["need"]).lower().split()}
	if info["need"].lower().replace("https://graph.microsoft.com/", "") not in granted:
		raise MailError("rejected", "mail permission was not granted")
	claims = _claims(answer.get("id_token", ""))
	email = claims.get("email") or claims.get("preferred_username") or hint
	return email, _tokenDict(answer, client, None)


def _tokenDict(answer, client, old):
	return {
		"access": answer["access_token"],
		"refresh": answer.get("refresh_token") or (old or {}).get("refresh", ""),
		"expires": time.time() + int(answer.get("expires_in", 3600)) - 120,
		"client": dict(client),
	}


def refresh(service, token, post=_post):
	client = token["client"]
	data = {"client_id": client["client_id"], "refresh_token": token["refresh"], "grant_type": "refresh_token"}
	if client.get("client_secret"):
		data["client_secret"] = client["client_secret"]
	# No scope: the answer then covers what the user granted at sign-in, also for accounts from older versions
	return _tokenDict(post(SERVICES[service]["token"], data), client, token)
