"""Runs MailAssist's engine against a real Dovecot IMAP server and a local SMTP server, both with TLS."""
import os, pathlib, shutil, socket, ssl, subprocess, sys, time, types

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
pkg = types.ModuleType("mailAssist")
pkg.__path__ = [str(ROOT / "addon" / "globalPlugins" / "mailAssist")]
sys.modules.setdefault("mailAssist", pkg)


def freePort():
	with socket.socket() as s:
		s.bind(("127.0.0.1", 0))
		return s.getsockname()[1]


@pytest.fixture(scope="session")
def cert(tmp_path_factory):
	d = tmp_path_factory.mktemp("cert")
	subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", d / "key.pem", "-out", d / "cert.pem",
		"-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
	from mailAssist.core import imap, smtp
	real = imap.sslContext

	def trusted():
		c = real()
		c.load_verify_locations(d / "cert.pem")
		return c
	imap.sslContext = smtp.sslContext = trusted
	imap._realContext = real
	return d


@pytest.fixture
def dovecot(cert, tmp_path_factory):
	if not shutil.which("dovecot"):
		pytest.skip("dovecot is not installed")
	base = pathlib.Path("/tmp/ma-%d" % os.getpid()) / str(time.time_ns())
	mail = base / "mail"
	mail.mkdir(parents=True)
	shutil.chown(mail, "mail", "mail")
	for p in (base.parent, base):
		p.chmod(0o755)
	port = freePort()
	(base / "users").write_text("test@example.com:{PLAIN}รหัส secret\"1\n")
	(base / "d.conf").write_text(f"""
base_dir = {base}/run
log_path = {base}/log
protocols = imap
listen = 127.0.0.1
ssl = required
ssl_cert = <{cert}/cert.pem
ssl_key = <{cert}/key.pem
auth_mechanisms = plain
mail_location = maildir:{mail}/%u
mail_uid = mail
mail_gid = mail
first_valid_uid = 1
passdb {{
  driver = passwd-file
  args = {base}/users
}}
userdb {{
  driver = static
  args = uid=mail gid=mail home={mail}/%u
}}
service imap-login {{
  inet_listener imap {{
    port = 0
  }}
  inet_listener imaps {{
    port = {port}
    ssl = yes
  }}
}}
namespace inbox {{
  inbox = yes
  separator = /
  mailbox Trash {{
    auto = create
    special_use = \\Trash
  }}
  mailbox Sent {{
    auto = create
    special_use = \\Sent
  }}
  mailbox Archive {{
    auto = create
    special_use = \\Archive
  }}
}}
""")
	proc = subprocess.Popen(["dovecot", "-F", "-c", str(base / "d.conf")], stderr=subprocess.PIPE)
	for _ in range(100):
		try:
			socket.create_connection(("127.0.0.1", port), 0.2).close()
			break
		except OSError:
			time.sleep(0.05)
	else:
		proc.kill()
		raise RuntimeError(proc.stderr.read())
	yield types.SimpleNamespace(port=port, proc=proc, base=base)
	proc.terminate()
	proc.wait()
	shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def smtpd(cert):
	from aiosmtpd.controller import Controller
	from aiosmtpd.smtp import AuthResult

	class Handler:
		def __init__(self):
			self.got = []

		async def handle_RCPT(self, server, session, envelope, address, options):
			if address.startswith("bad"):
				return "550 no such user"
			envelope.rcpt_tos.append(address)
			return "250 OK"

		async def handle_DATA(self, server, session, envelope):
			self.got.append((envelope.mail_from, envelope.rcpt_tos, envelope.content, session.host_name))
			return "250 OK"

	ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
	ctx.load_cert_chain(cert / "cert.pem", cert / "key.pem")
	handler = Handler()

	def auth(server, session, envelope, mechanism, data):
		return AuthResult(success=data.password in (b"secret", b"pw"))
	c = Controller(handler, hostname="127.0.0.1", port=freePort(), tls_context=ctx, auth_required=True, authenticator=auth,
		data_size_limit=0)
	c.start()
	handler.port = c.port
	yield handler
	c.stop()
