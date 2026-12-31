"""Certificates like those of antivirus programs and older mail servers."""
import http.server, shutil, ssl, subprocess, threading

import pytest

from mailAssist.core import imap, oauth
from mailAssist.core.errors import MailError

if not shutil.which("openssl"):
	pytest.skip("openssl is not installed", allow_module_level=True)

CONF = """[req]
distinguished_name=dn
prompt=no
[dn]
CN=Old CA
[ca]
basicConstraints=CA:TRUE
[leaf]
subjectAltName=DNS:%s
"""


def makeServer(d, name):
	def run(*args):
		subprocess.run(["openssl", *map(str, args)], check=True, capture_output=True)
	(d / "c.cnf").write_text(CONF % name)
	run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", d / "ca.key", "-out", d / "ca.pem", "-days", 2, "-config", d / "c.cnf", "-extensions", "ca")
	run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", d / "s.key", "-out", d / "s.csr", "-subj", "/CN=server", "-config", d / "c.cnf")
	run("x509", "-req", "-in", d / "s.csr", "-CA", d / "ca.pem", "-CAkey", d / "ca.key", "-CAcreateserial", "-out", d / "s.pem", "-days", 2,
		"-extfile", d / "c.cnf", "-extensions", "leaf")

	class Handler(http.server.BaseHTTPRequestHandler):
		def do_POST(self):
			self.rfile.read(int(self.headers["Content-Length"]))
			self.send_response(200)
			self.end_headers()
			self.wfile.write(b'{"ok": 1}')

		def log_message(self, *a):
			pass

	class Server(http.server.ThreadingHTTPServer):
		def handle_error(self, *a):
			pass
	server = Server(("127.0.0.1", 0), Handler)
	ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
	ctx.load_cert_chain(d / "s.pem", d / "s.key")
	server.socket = ctx.wrap_socket(server.socket, server_side=True)
	threading.Thread(target=server.serve_forever, daemon=True).start()
	return server


def test_flawed_authority(tmp_path, monkeypatch):
	real = getattr(imap, "_realContext", imap.sslContext)

	def trusting(strict=False):
		c = ssl.create_default_context() if strict else real()
		c.load_verify_locations(tmp_path / "ca.pem")
		return c
	server = makeServer(tmp_path, "localhost")
	url = "https://localhost:%d/" % server.server_address[1]
	# the reported problem
	monkeypatch.setattr(oauth, "sslContext", lambda: trusting(True))
	if ssl.create_default_context().verify_flags & ssl.VERIFY_X509_STRICT:
		with pytest.raises(MailError) as e:
			oauth._post(url, {})
		assert e.value.code == "certificate" and "Basic Constraints" in e.value.detail
	# trusted authority: accepted now
	monkeypatch.setattr(oauth, "sslContext", trusting)
	assert oauth._post(url, {}) == {"ok": 1}
	# unknown authority: still refused
	monkeypatch.setattr(oauth, "sslContext", real)
	with pytest.raises(MailError) as e:
		oauth._post(url, {})
	assert e.value.code == "certificate"
	server.shutdown()


def test_wrong_name_is_refused(tmp_path, monkeypatch):
	real = getattr(imap, "_realContext", imap.sslContext)

	def trusting():
		c = real()
		c.load_verify_locations(tmp_path / "ca.pem")
		return c
	server = makeServer(tmp_path, "other.example")
	monkeypatch.setattr(oauth, "sslContext", trusting)
	with pytest.raises(MailError) as e:
		oauth._post("https://localhost:%d/" % server.server_address[1], {})
	assert e.value.code == "certificate" and "ostname" in e.value.detail
	server.shutdown()
