"""The console's own https listener (docs/console.md, "https";
cousin_lib/console/tls.py): config/console.toml [tls], a second listener
with the same routes behind TLS 1.2 or later, HSTS and a Secure session
cookie there, plain http kept for loopback with a 308 for everyone else
when redirect_http is on, and a renewed certificate picked up without a
restart while a broken one keeps the old.

The certificates are made at test time, throwaway and self-signed: with
the `cryptography` package when it is installed, else the `openssl`
binary; with neither the cases skip and say why."""
import dataclasses
import datetime
import http.client
import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import tomllib
import unittest
import warnings
from unittest import mock

from cousin_lib.console import app, auth, tls
from tests.console._harness import ConsoleCase

NAME = "console.example.invalid"


def _with_cryptography(cert, key, cn, days):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    import ipaddress
    private = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)
    built = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
             .public_key(private.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - datetime.timedelta(minutes=5))
             .not_valid_after(now + datetime.timedelta(days=days))
             .add_extension(x509.SubjectAlternativeName([
                 x509.DNSName(NAME), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                 critical=False)
             .sign(private, hashes.SHA256()))
    cert.write_bytes(built.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(private.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))


def _with_openssl(cert, key, cn, days):
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
         "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", str(days), "-subj", "/CN=%s" % cn,
         "-addext", "subjectAltName=DNS:%s,IP:127.0.0.1" % NAME],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _maker():
    try:
        import cryptography  # noqa: F401
        return _with_cryptography
    except ImportError:
        pass
    if shutil.which("openssl"):
        return _with_openssl
    return None


MAKE = _maker()


def make_pair(directory, cn, *, days=2):
    """A throwaway self-signed EC pair for `cn` (SANs: the example name and
    127.0.0.1), written into `directory` as <cn>.crt and <cn>.key."""
    directory.mkdir(parents=True, exist_ok=True)
    cert, key = directory / ("%s.crt" % cn), directory / ("%s.key" % cn)
    MAKE(cert, key, cn, days)
    os.chmod(key, 0o600)
    return cert, key


def der(cert):
    return ssl.PEM_cert_to_DER_cert(cert.read_text())


def client_context(**versions):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    for attr, value in versions.items():
        setattr(ctx, attr, value)
    return ctx


@unittest.skipIf(MAKE is None, "neither the cryptography package nor openssl is here:"
                               " no certificate can be made")
class TLSCase(ConsoleCase):
    def setUp(self):
        super().setUp()
        self.tlsdir = self.root / ".secrets" / "console-tls"
        self.cert, self.key = make_pair(self.tlsdir, "first")
        # the configured names: one pair of files, overwritten on renewal
        self.live_cert, self.live_key = self.tlsdir / "tls.crt", self.tlsdir / "tls.key"
        self.install(self.cert, self.key)

    def install(self, cert, key):
        """Put a pair at the configured paths, as a renewal tool does, with
        an mtime that differs from the last even on a coarse clock."""
        for src, dst in ((cert, self.live_cert), (key, self.live_key)):
            tmp = dst.with_suffix(".new")
            shutil.copyfile(src, tmp)
            os.chmod(tmp, 0o600)
            os.replace(tmp, dst)
            stamp = time.time_ns() + getattr(self, "_bump", 0)
            os.utime(dst, ns=(stamp, stamp))
        self._bump = getattr(self, "_bump", 0) + 2_000_000_000

    def config(self, *, redirect=True):
        return tls.TLSConfig(cert_rel=".secrets/console-tls/tls.crt",
                             key_rel=".secrets/console-tls/tls.key",
                             cert=self.live_cert, key=self.live_key, port=0,
                             redirect_http=redirect)

    def serve_tls(self, *, redirect=True, poll=None, **kw):
        return self.serve(tls=self.config(redirect=redirect), tls_poll_seconds=poll, **kw)

    def https(self, method, path, body=None, headers=None, ctx=None):
        conn = http.client.HTTPSConnection("127.0.0.1", self.server.tls_port,
                                           context=ctx or client_context(), timeout=30)
        self.addCleanup(conn.close)
        conn.request(method, path, body=json.dumps(body).encode() if body is not None
                     else None, headers=dict({"Content-Type": "application/json"},
                                             **(headers or {})))
        version = conn.sock.version()
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), resp.read(), version

    def peer_cert(self):
        with socket.create_connection(("127.0.0.1", self.server.tls_port), 10) as raw:
            with client_context().wrap_socket(raw) as conn:
                return conn.getpeercert(binary_form=True)

    def wait_for(self, predicate, what, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        self.fail("timed out waiting for %s" % what)


class Loader(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        import pathlib
        self.root = pathlib.Path(tmp.name)
        (self.root / "config").mkdir()

    def write(self, text):
        (self.root / "config" / "console.toml").write_text(text)

    def test_no_file_and_no_table_are_off(self):
        self.assertIsNone(tls.load_config(self.root))
        self.write("# nothing here yet\n")
        self.assertIsNone(tls.load_config(self.root))

    def test_a_full_table_is_read_with_paths_under_the_root(self):
        self.write('[tls]\ncert = "a/tls.crt"\nkey = "a/tls.key"\nport = 9443\n'
                   'redirect_http = true\n')
        config = tls.load_config(self.root)
        self.assertEqual(config.cert, self.root / "a" / "tls.crt")
        self.assertEqual(config.key_rel, "a/tls.key")
        self.assertEqual((config.port, config.redirect_http), (9443, True))

    def test_the_port_defaults_and_redirect_is_off_by_default(self):
        self.write('[tls]\ncert = "c"\nkey = "k"\n')
        config = tls.load_config(self.root)
        self.assertEqual((config.port, config.redirect_http), (8443, False))

    def test_wrong_values_are_errors_never_off(self):
        for text, word in (
                ('[tls]\ncert = "/etc/ssl/c.pem"\nkey = "k"\n', "absolute"),
                ('[tls]\ncert = "../c.pem"\nkey = "k"\n', "leaves the framework root"),
                ('[tls]\ncert = "c"\nkey = "x/../../k"\n', "leaves the framework root"),
                ('[tls]\ncert = "c"\n', "needs key"),
                ('[tls]\ncert = "c"\nkey = "k"\nport = 70000\n', "port"),
                ('[tls]\ncert = "c"\nkey = "k"\nport = "8443"\n', "port"),
                ('[tls]\ncert = "c"\nkey = "k"\nredirect_http = "yes"\n', "redirect_http"),
                ('[tls]\ncert = "c"\nkey = "k"\nredirect = true\n', "unknown key redirect"),
                ('[tsl]\ncert = "c"\n', "unknown key tsl"),
                ('tls = "on"\n', "must be a table"),
                ('[tls\n', "does not parse")):
            self.write(text)
            with self.assertRaises(tls.TLSConfigError, msg=text) as caught:
                tls.load_config(self.root)
            self.assertIn(word, str(caught.exception), text)

    def test_flags_override_the_file_or_stand_alone(self):
        self.assertEqual(tls.load_config(self.root, cert="c", key="k", port=9000).port, 9000)
        self.write('[tls]\ncert = "c"\nkey = "k"\nport = 9443\nredirect_http = true\n')
        config = tls.load_config(self.root, cert="other.crt")
        self.assertEqual((config.cert_rel, config.key_rel, config.port, config.redirect_http),
                         ("other.crt", "k", 9443, True))
        with self.assertRaises(tls.TLSConfigError):
            tls.load_config(self.root, key="/abs.key")


class NoTlsIsTodaysConsole(ConsoleCase):
    def test_without_a_tls_table_there_is_one_listener(self):
        (self.root / "config" / "console.toml").write_text("# https later\n")
        server = app.build_console_from_cli(["--root", str(self.root), "--port", "0",
                                             "--tmux-bin", str(self.tmux)])
        self.addCleanup(server.stop)
        server.start()
        self.server = server
        self.assertIsNone(server.tls_httpd)
        self.assertIsNone(server.tls_port)
        self.assertIsNone(app.https_banner(server))
        status, hdrs, _body = self.get("/api/version", raw=True)
        self.assertEqual(status, 200)
        self.assertNotIn("Strict-Transport-Security", hdrs)
        self.assertEqual([t.name for t in threading.enumerate() if t.name == "console-https"],
                         [])


class HttpsListener(TLSCase):
    def test_a_route_is_served_over_tls_with_hsts(self):
        self.serve_tls()
        status, headers, body, version = self.https("GET", "/api/version")
        self.assertEqual(status, 200, body)
        self.assertIn("version", json.loads(body))
        self.assertIn(version, ("TLSv1.2", "TLSv1.3"))
        self.assertEqual(dict(headers).get("Strict-Transport-Security"), "max-age=31536000")
        # the static pages too, and an error answer
        status, headers, _body, _v = self.https("GET", "/no-such-page.js")
        self.assertEqual(dict(headers).get("Strict-Transport-Security"), "max-age=31536000")
        # and TLS 1.2 itself is accepted, not only 1.3
        status, _h, _b, version = self.https(
            "GET", "/api/version", ctx=client_context(maximum_version=ssl.TLSVersion.TLSv1_2))
        self.assertEqual((status, version), (200, "TLSv1.2"))

    def test_the_certificate_served_is_the_configured_one(self):
        self.serve_tls()
        self.assertEqual(self.peer_cert(), der(self.cert))
        ctx = ssl.create_default_context(cafile=str(self.cert))
        status, _h, _b, _v = self.https("GET", "/api/version", ctx=ctx)
        self.assertEqual(status, 200)

    def test_tls_1_1_is_refused(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            self._tls_1_1_is_refused()

    def _tls_1_1_is_refused(self):
        old = client_context(minimum_version=ssl.TLSVersion.TLSv1_1,
                             maximum_version=ssl.TLSVersion.TLSv1_1)
        try:
            old.set_ciphers("DEFAULT:@SECLEVEL=0")
        except ssl.SSLError:
            self.skipTest("this OpenSSL has no cipher for TLS 1.1")
        # the client can speak 1.1 at all: against a server that allows it
        permissive = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        permissive.minimum_version = ssl.TLSVersion.TLSv1
        permissive.set_ciphers("DEFAULT:@SECLEVEL=0")
        permissive.load_cert_chain(str(self.cert), str(self.key))
        if not self._handshakes(permissive, old):
            self.skipTest("this OpenSSL will not speak TLS 1.1 even at security level 0")
        self.serve_tls()
        with socket.create_connection(("127.0.0.1", self.server.tls_port), 10) as raw:
            with self.assertRaises((ssl.SSLError, OSError)):
                old.wrap_socket(raw).close()

    def _handshakes(self, server_ctx, client_ctx):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        result = {}

        def accept():
            conn, _ = listener.accept()
            try:
                server_ctx.wrap_socket(conn, server_side=True).close()
            except (ssl.SSLError, OSError):
                conn.close()
        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        try:
            with socket.create_connection(listener.getsockname(), 10) as raw:
                with client_ctx.wrap_socket(raw) as conn:
                    result["version"] = conn.version()
        except (ssl.SSLError, OSError):
            return False
        finally:
            thread.join(10)
        return result.get("version") == "TLSv1.1"

    def test_the_session_cookie_is_secure_on_https_only(self):
        auth.Users(self.root / "config" / "console-users.json").set_password(
            "ana", "correct horse")
        self.serve_tls()
        status, headers, body, _v = self.https("POST", "/api/auth/login",
                                               {"user": "ana", "password": "correct horse"})
        self.assertEqual(status, 200, body)
        cookie = dict(headers)["Set-Cookie"]
        self.assertIn("console_session=", cookie)
        self.assertIn("Secure", [p.strip() for p in cookie.split(";")])
        # the same login on the loopback http listener stays as today
        status, hdrs, _body = self.request("POST", "/api/auth/login",
                                           {"user": "ana", "password": "correct horse"},
                                           raw=True)
        self.assertEqual(status, 200)
        self.assertNotIn("Secure", [p.strip() for p in hdrs["Set-Cookie"].split(";")])
        # and the https session works on the next request
        token = cookie.split(";", 1)[0]
        status, _h, body, _v = self.https("GET", "/api/auth/me", headers={"Cookie": token})
        self.assertEqual(json.loads(body)["user"], "ana")

    def test_the_event_stream_runs_over_tls(self):
        self.serve_tls()
        with socket.create_connection(("127.0.0.1", self.server.tls_port), 10) as raw:
            with client_context().wrap_socket(raw) as conn:
                conn.settimeout(20)
                conn.sendall(b"GET /api/events HTTP/1.1\r\nHost: x\r\n\r\n")
                got = b""
                while b'"kind": "snapshot"' not in got:
                    chunk = conn.recv(65536)
                    self.assertTrue(chunk, got[:300])
                    got += chunk
                head = got.split(b"\r\n\r\n", 1)[0].decode()
                self.assertIn("text/event-stream", head)
                self.assertIn("Strict-Transport-Security: max-age=31536000", head)
                # a frame emitted after the snapshot still arrives: the
                # stream is live, not one buffered answer
                self.server.emit("tracker-change", {"probe": "over-tls"})
                while b'"probe": "over-tls"' not in got:
                    chunk = conn.recv(65536)
                    self.assertTrue(chunk, got[-300:])
                    got += chunk

    def test_a_silent_client_does_not_hold_up_the_next(self):
        self.serve_tls()
        # connects, never sends a ClientHello: its handshake waits in its
        # own thread, never in the accept loop
        silent = socket.create_connection(("127.0.0.1", self.server.tls_port), 10)
        self.addCleanup(silent.close)
        time.sleep(0.3)
        started = time.monotonic()
        status, _h, _b, _v = self.https("GET", "/api/version")
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - started, 5)


class PlainHttpBeside(TLSCase):
    def from_address(self, address):
        """The http listener's next connections seem to come from
        `address` (a non-loopback client this test host cannot be)."""
        real = self.server.httpd.get_request

        def fake():
            conn, (_host, port) = real()
            return conn, (address, port)
        patcher = mock.patch.object(self.server.httpd, "get_request", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def plain(self, method, path, host, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=30)
        self.addCleanup(conn.close)
        conn.putrequest(method, path, skip_host=True)
        if host is not None:
            conn.putheader("Host", host)
        data = json.dumps(body).encode() if body is not None else b""
        conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read()

    def test_loopback_is_served_plain_with_redirect_on(self):
        self.serve_tls(redirect=True)
        status, hdrs, body = self.get("/api/version", raw=True)
        self.assertEqual(status, 200, body)
        self.assertNotIn("Strict-Transport-Security", hdrs)

    def test_another_host_is_sent_to_the_https_url(self):
        self.serve_tls(redirect=True)
        self.from_address("198.51.100.50")
        tls_port = self.server.tls_port
        status, hdrs, _body = self.plain("GET", "/api/cousins?x=1&y=two", "%s:%d"
                                         % (NAME, self.server.port))
        self.assertEqual(status, 308)
        self.assertEqual(hdrs["Location"], "https://%s:%d/api/cousins?x=1&y=two"
                         % (NAME, tls_port))
        status, hdrs, _body = self.plain("POST", "/api/auth/login", "[fd00::5]:8600",
                                         {"user": "a", "password": "b"})
        self.assertEqual((status, hdrs["Location"]),
                         (308, "https://[fd00::5]:%d/api/auth/login" % tls_port))
        status, hdrs, _body = self.plain("GET", "/", "198.51.100.2")
        self.assertEqual((status, hdrs["Location"]), (308, "https://198.51.100.2:%d/" % tls_port))
        status, _hdrs, _body = self.plain("GET", "/", "bad host\\name")
        self.assertEqual(status, 400)

    def test_the_machine_doors_are_never_redirected(self):
        self.serve_tls(redirect=True)
        self.from_address("198.51.100.50")
        for path in ("/hive/checkin", "/peer/send"):
            status, _hdrs, _body = self.plain("POST", path, NAME, {})
            self.assertNotEqual(status, 308, path)

    def test_redirect_off_serves_every_client_plain(self):
        self.serve_tls(redirect=False)
        self.from_address("198.51.100.50")
        status, _hdrs, body = self.plain("GET", "/api/version", NAME)
        self.assertEqual(status, 200, body)

    def test_an_address_the_guard_refuses_still_gets_its_403(self):
        self.serve_tls(redirect=True, guard=lambda addr: addr != "198.51.100.9")
        self.from_address("198.51.100.9")
        status, _hdrs, _body = self.plain("GET", "/api/version", NAME)
        self.assertEqual(status, 403)


class Renewal(TLSCase):
    def test_a_renewed_pair_serves_new_connections_without_a_restart(self):
        self.serve_tls(poll=0.1)
        self.assertEqual(self.peer_cert(), der(self.cert))
        cert2, key2 = make_pair(self.tlsdir, "second")
        loaded = self.server.tls.loaded_at
        with mock.patch("sys.stdout") as out:
            self.install(cert2, key2)
            self.wait_for(lambda: self.server.tls.loaded_at != loaded, "the reload")
        self.assertIn("certificate reloaded (second",
                      "".join(str(c) for c in out.write.call_args_list))
        self.assertEqual(self.peer_cert(), der(cert2))
        state = self.server.tls.snapshot()
        self.assertEqual((state["subject_cn"], state["key_matches"], state["error"]),
                         ("second", True, None))

    def test_a_broken_pair_keeps_the_old_certificate(self):
        self.serve_tls(poll=0.1)
        cert2, _key2 = make_pair(self.tlsdir, "second")
        with mock.patch("sys.stderr") as err:
            self.install(cert2, self.key)        # a new cert with the old key
            self.wait_for(lambda: self.server.tls.error is not None, "the failed reload")
        self.assertIn("does not match", self.server.tls.error)
        self.assertIn("old one keeps serving", "".join(str(c) for c in err.write.call_args_list))
        self.assertEqual(self.peer_cert(), der(self.cert))
        state = self.server.tls.snapshot()
        self.assertEqual((state["subject_cn"], state["key_matches"]), ("first", False))
        # garbage in place of the cert: still the old one
        self.live_cert.write_text("not a certificate\n")
        os.utime(self.live_cert, ns=(time.time_ns() + 9_000_000_000,) * 2)
        with mock.patch("sys.stderr"):
            self.wait_for(lambda: "does not load" in (self.server.tls.error or ""),
                          "the second failed reload")
        self.assertEqual(self.peer_cert(), der(self.cert))
        # and a good pair after the broken one is taken
        cert3, key3 = make_pair(self.tlsdir, "third")
        with mock.patch("sys.stdout"):
            self.install(cert3, key3)
            self.wait_for(lambda: self.server.tls.error is None, "the recovery")
        self.assertEqual(self.peer_cert(), der(cert3))

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "no SIGHUP here")
    def test_sighup_reloads_now(self):
        self.serve_tls(poll=3600)
        previous = app.install_sighup(self.server)
        self.addCleanup(signal.signal, signal.SIGHUP, previous)
        cert2, key2 = make_pair(self.tlsdir, "second")
        self.install(cert2, key2)
        with mock.patch("sys.stdout"):
            os.kill(os.getpid(), signal.SIGHUP)
            self.wait_for(lambda: self.server.tls.snapshot()["subject_cn"] == "second",
                          "the SIGHUP reload")
        self.assertEqual(self.peer_cert(), der(cert2))


class Startup(TLSCase):
    def test_a_pair_that_does_not_load_stops_the_start(self):
        cert2, _ = make_pair(self.tlsdir, "second")
        (self.root / "config" / "console.toml").write_text(
            '[tls]\ncert = ".secrets/console-tls/second.crt"\n'
            'key = ".secrets/console-tls/first.key"\nport = %d\n' % self._free_port())
        with mock.patch("sys.stderr") as err:
            code = app.console_main(["--root", str(self.root), "--port", "0"])
        self.assertEqual(code, 2)
        self.assertIn("does not match", "".join(str(c) for c in err.write.call_args_list))

    def test_the_startup_line_names_the_https_url(self):
        server = self.serve_tls()
        line = app.https_banner(server)
        self.assertIn("https://127.0.0.1:%d/" % server.tls_port, line)
        self.assertIn(NAME, line)
        wildcard = dataclasses.replace(self.config(), port=0)
        other = app.ConsoleServer(self.root, host="0.0.0.0", port=0, tls=wildcard,
                                  tmux_bin=str(self.tmux))
        self.addCleanup(other.httpd.server_close)
        self.addCleanup(other.tls_httpd.server_close)
        self.assertEqual(other.https_url(), "https://%s:%d/" % (NAME, other.tls_port))

    def _free_port(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]


class SystemConfig(TLSCase):
    def cfg(self):
        return self.root / "config" / "console.toml"

    def change(self, changes, removes=()):
        return self.post("/api/system/config/console", {"changes": [
            {"table": t, "key": k, "value": v} for t, k, v in changes],
            "remove_tables": list(removes)})

    def test_absent_and_not_running(self):
        self.serve()
        status, body = self.get("/api/system/config")
        self.assertEqual(status, 200, body)
        console = body["files"]["console"]
        self.assertEqual((console["path"], console["exists"], console["running"]),
                         ("config/console.toml", False, None))
        self.assertIn("restart", console["applies"])
        self.assertEqual(console["restart"]["services"], ["console"])

    def test_paths_outside_the_root_are_refused(self):
        self.serve()
        for cert in ("/etc/ssl/certs/x.pem", "../outside.crt", ".secrets/../../x.crt"):
            status, body = self.change([("tls", "cert", cert),
                                        ("tls", "key", ".secrets/console-tls/tls.key")])
            self.assertEqual(status, 400, (cert, body))
            self.assertNotIn("console-config-check", body["error"])
        self.assertFalse(self.cfg().exists())

    def test_a_pair_that_does_not_load_is_refused(self):
        self.serve()
        cert2, _ = make_pair(self.tlsdir, "second")
        status, body = self.change([("tls", "cert", ".secrets/console-tls/second.crt"),
                                    ("tls", "key", ".secrets/console-tls/first.key")])
        self.assertEqual(status, 400, body)
        self.assertIn("does not match", body["error"])
        status, body = self.change([("tls", "cert", ".secrets/console-tls/none.crt"),
                                    ("tls", "key", ".secrets/console-tls/first.key")])
        self.assertEqual(status, 400, body)
        self.assertIn("does not exist", body["error"])
        self.assertFalse(self.cfg().exists())

    def test_a_good_table_is_written_and_removed(self):
        self.serve()
        status, body = self.change([("tls", "cert", ".secrets/console-tls/tls.crt"),
                                    ("tls", "key", ".secrets/console-tls/tls.key"),
                                    ("tls", "port", 8443), ("tls", "redirect_http", True)])
        self.assertEqual(status, 200, body)
        self.assertEqual(body["file"]["values"], {
            "tls.cert": ".secrets/console-tls/tls.crt", "tls.key": ".secrets/console-tls/tls.key",
            "tls.port": 8443, "tls.redirect_http": True})
        self.assertIsNone(body["file"]["error"])
        self.assertEqual(tomllib.loads(self.cfg().read_text())["tls"]["port"], 8443)
        status, body = self.change([("tls", "port", "8443")])
        self.assertEqual(status, 400, body)
        status, body = self.change([("tls", "port", 70000)])
        self.assertEqual(status, 400, body)
        status, body = self.post("/api/system/config/console",
                                 {"changes": [], "remove_tables": ["tls"]})
        self.assertEqual(status, 200, body)
        self.assertEqual(tomllib.loads(self.cfg().read_text()), {})

    def test_the_serving_certificate_is_shown_never_the_key(self):
        self.serve_tls()
        status, body = self.get("/api/system/config")
        self.assertEqual(status, 200, body)
        running = body["files"]["console"]["running"]
        self.assertEqual(running["subject_cn"], "first")
        self.assertIn(NAME, running["sans"])
        self.assertTrue(running["not_after"])
        self.assertGreater(running["not_after_epoch"], time.time())
        self.assertEqual((running["key_matches"], running["error"], running["expired"]),
                         (True, None, False))
        self.assertTrue(running["loaded_at"])
        self.assertEqual(running["url"], "https://127.0.0.1:%d/" % self.server.tls_port)
        dumped = json.dumps(body)
        self.assertNotIn("PRIVATE KEY", dumped)
        key_body = "".join(l for l in self.key.read_text().splitlines()
                           if not l.startswith("-----"))
        for i in range(0, len(key_body) - 16, 16):
            self.assertNotIn(key_body[i:i + 16], dumped)

    def test_a_failed_renewal_shows_on_the_page(self):
        self.serve_tls(poll=0.1)
        cert2, _ = make_pair(self.tlsdir, "second")
        with mock.patch("sys.stderr"):
            self.install(cert2, self.key)
            self.wait_for(lambda: self.server.tls.error is not None, "the failed reload")
        _, body = self.get("/api/system/config")
        running = body["files"]["console"]["running"]
        self.assertIn("does not match", running["error"])
        self.assertEqual((running["subject_cn"], running["key_matches"]), ("first", False))


class SystemPanel(unittest.TestCase):
    """system.jsx, pinned by text as test_static_system pins the rest."""

    def test_the_config_tab_edits_console_toml_and_shows_the_certificate(self):
        from tests.console.test_static_system import _component, _read
        src = _read("system.jsx")
        self.assertIn("<SysConsoleTlsEditor", _component(src, "SysConfigEditors"))
        panel = _component(src, "SysConsoleTlsEditor")
        for piece in ('name="console"', "<SysTlsRunning", "<SysRestartOffer",
                      'remove_tables: ["tls"]'):
            self.assertIn(piece, panel)
        running = _component(src, "SysTlsRunning")
        for key in ("subject_cn", "sans", "not_after", "key_matches", "loaded_at",
                    "checked_at", "error"):
            self.assertIn("running.%s" % key, running)


if __name__ == "__main__":
    unittest.main()
