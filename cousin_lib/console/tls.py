"""The console's own https listener (docs/console.md, "https").

Three parts:

- the config: `load_config(root)` reads `config/console.toml`'s `[tls]`
  table (cert, key, port, redirect_http), the CLI's --tls-cert,
  --tls-key and --tls-port over it. No file, or no `[tls]` and no flag:
  None, and the console is plain http exactly as before. A file that is
  there but wrong is a `TLSConfigError` naming it, never "off".
- the certificate: `CertStore` holds the SSLContext new connections are
  wrapped with. It re-reads the cert and key when their files change
  (`poll()`, every `poll_seconds` on its own thread, or `reload(force=
  True)` on a SIGHUP) and swaps in a fresh context only when the new
  pair loads: a broken pair keeps the old context and records the
  error. `snapshot()` is what the System page shows: the serving
  certificate's names and dates and the last reload, never key material.
- the listener: `TLSServer`, a ThreadingHTTPServer that accepts plain
  TCP and does the TLS handshake in the connection's own thread, under
  a timeout, so a slow or silent client holds only its own thread.
"""
from __future__ import annotations

import dataclasses
import os
import socket
import ssl
import sys
import threading
import time
import tomllib
from http.server import ThreadingHTTPServer
from pathlib import Path

from cousin_lib.config import MissingConfigError

CONFIG_FILE = "console.toml"
DEFAULT_PORT = 8443
HSTS = "max-age=31536000"
HANDSHAKE_TIMEOUT = 10.0
POLL_SECONDS = 60.0
_TLS_KEYS = ("cert", "key", "port", "redirect_http")


class TLSConfigError(MissingConfigError):
    """config/console.toml, a --tls flag or the pair it names is unusable.
    `key_mismatch`: the key loads but is not the certificate's."""

    def __init__(self, message, *, key_mismatch=False):
        super().__init__(message)
        self.key_mismatch = key_mismatch


@dataclasses.dataclass(frozen=True)
class TLSConfig:
    cert_rel: str
    key_rel: str
    cert: Path
    key: Path
    port: int = DEFAULT_PORT
    redirect_http: bool = False
    source: str = "config/" + CONFIG_FILE


def _under(root, rel, what):
    """<root>/<rel>, normalized, not resolved (the accounts rule): relative,
    and never above the root. A symlink under the root is followed when
    the file is read, as a renewal tool's links are."""
    if not isinstance(rel, str) or not rel.strip() or "\n" in rel or "\r" in rel:
        raise TLSConfigError("%s must be a path under the framework root" % what)
    if os.path.isabs(rel):
        raise TLSConfigError("%s must be relative to the framework root, got an absolute"
                             " path" % what)
    base = os.path.normpath(os.path.abspath(str(root)))
    path = os.path.normpath(os.path.join(base, rel))
    if not path.startswith(base + os.sep):
        raise TLSConfigError("%s leaves the framework root" % what)
    return Path(path)


def config_from_data(root, data, *, cert=None, key=None, port=None, where=None):
    """The TLSConfig a parsed console.toml (`data`) and the flags give, or
    None for neither; TLSConfigError for a wrong value."""
    where = where or "config/" + CONFIG_FILE
    if not isinstance(data, dict):
        raise TLSConfigError("%s must be a TOML table" % where)
    unknown = sorted(set(data) - {"tls"})
    if unknown:
        raise TLSConfigError("%s: unknown key %s (only [tls] is read)"
                             % (where, ", ".join(unknown)))
    table = data.get("tls")
    if table is not None and not isinstance(table, dict):
        raise TLSConfigError("%s: tls must be a table, [tls]" % where)
    flags = any(v is not None for v in (cert, key, port))
    if table is None and not flags:
        return None
    table = dict(table or {})
    unknown = sorted(set(table) - set(_TLS_KEYS))
    if unknown:
        raise TLSConfigError("%s [tls]: unknown key %s (the keys are %s)"
                             % (where, ", ".join(unknown), ", ".join(_TLS_KEYS)))
    if cert is not None:
        table["cert"] = cert
    if key is not None:
        table["key"] = key
    if port is not None:
        table["port"] = port
    for name in ("cert", "key"):
        if name not in table:
            raise TLSConfigError("%s [tls] needs %s: the PEM %s, a path under the root"
                                 % (where, name, "certificate chain" if name == "cert"
                                    else "private key"))
    cert_path = _under(root, table["cert"], "%s [tls] cert" % where)
    key_path = _under(root, table["key"], "%s [tls] key" % where)
    value = table.get("port", DEFAULT_PORT)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise TLSConfigError("%s [tls] port must be a whole number from 1 to 65535" % where)
    redirect = table.get("redirect_http", False)
    if not isinstance(redirect, bool):
        raise TLSConfigError("%s [tls] redirect_http must be true or false" % where)
    return TLSConfig(cert_rel=table["cert"], key_rel=table["key"], cert=cert_path,
                     key=key_path, port=value, redirect_http=redirect,
                     source=(where if not flags else "flags" if not data.get("tls")
                             else "%s and the --tls flags" % where))


def load_config(root, *, cert=None, key=None, port=None):
    """config/console.toml's [tls] with the flags over it: a TLSConfig, or
    None when neither asks for https."""
    path = Path(root) / "config" / CONFIG_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, UnicodeDecodeError) as err:
        raise TLSConfigError("config/%s is unreadable: %s" % (CONFIG_FILE, err))
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise TLSConfigError("config/%s does not parse: %s" % (CONFIG_FILE, err))
    return config_from_data(root, data, cert=cert, key=key, port=port)


# ---- the certificate -------------------------------------------------------

def _no_password():
    raise TLSConfigError("the key is encrypted: the console needs an unencrypted PEM key"
                         " (keep it mode 0600)")


def _names(rdns):
    out = {}
    for rdn in rdns or ():
        for key, value in rdn:
            out.setdefault(key, value)
    return out


def describe(cert_path):
    """The first certificate in a PEM file: its names and dates, from the
    file (public material only), or {} when this Python cannot decode it."""
    decode = getattr(getattr(ssl, "_ssl", None), "_test_decode_cert", None)
    if decode is None:
        return {}
    try:
        info = decode(str(cert_path))
    except (ssl.SSLError, OSError, ValueError):
        return {}
    not_after = info.get("notAfter")
    try:
        expires = ssl.cert_time_to_seconds(not_after) if not_after else None
    except ValueError:
        expires = None
    subject, issuer = _names(info.get("subject")), _names(info.get("issuer"))
    return {
        "subject_cn": subject.get("commonName"),
        "sans": [value for _kind, value in info.get("subjectAltName", ())],
        "issuer_cn": issuer.get("commonName"),
        "self_signed": info.get("subject") == info.get("issuer"),
        "not_before": info.get("notBefore"),
        "not_after": not_after,
        "not_after_epoch": expires,
    }


def build_context(config):
    """(SSLContext, certificate description) for the pair `config` names,
    or TLSConfigError saying which file and why. TLS 1.2 at least, the
    library's default server ciphers."""
    for rel, path, what in ((config.cert_rel, config.cert, "certificate"),
                            (config.key_rel, config.key, "key")):
        if not path.exists():
            raise TLSConfigError("the TLS %s %s does not exist" % (what, rel))
        if not path.is_file():
            raise TLSConfigError("the TLS %s %s is not a file" % (what, rel))
    info = describe(config.cert)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        ctx.load_cert_chain(str(config.cert), str(config.key), password=_no_password)
    except TLSConfigError as err:
        raise TLSConfigError("%s: %s" % (config.key_rel, err))
    except ssl.SSLError as err:
        if getattr(err, "reason", None) == "KEY_VALUES_MISMATCH":
            raise TLSConfigError("the key %s does not match the certificate %s"
                                 % (config.key_rel, config.cert_rel), key_mismatch=True)
        raise TLSConfigError("the TLS pair %s, %s does not load: %s"
                             % (config.cert_rel, config.key_rel,
                                getattr(err, "reason", None) or err))
    except OSError as err:
        raise TLSConfigError("the TLS pair %s, %s is unreadable: %s"
                             % (config.cert_rel, config.key_rel, err.strerror or err))
    return ctx, info


class CertStore:
    """The SSLContext the https listener wraps each new connection with,
    re-read when the files change. Construction loads the pair and raises
    TLSConfigError when it cannot: there is no old certificate to keep."""

    def __init__(self, config, *, poll_seconds=POLL_SECONDS):
        self.config = config
        self.poll_seconds = poll_seconds
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._attempted = None       # the files' signature last tried
        self.context = None
        self.info = {}
        self.loaded_at = None
        self.checked_at = None
        self.error = None
        self.error_at = None
        self.key_matches = None
        self.reloads = 0
        if not self.reload(force=True):
            raise TLSConfigError(self.error)

    def _signature(self):
        out = []
        for path in (self.config.cert, self.config.key):
            try:
                st = os.stat(path)
                out.append((st.st_mtime_ns, st.st_size, st.st_ino))
            except OSError:
                out.append(None)
        return tuple(out)

    def reload(self, *, force=False):
        """Load the pair again when its files changed since the last try
        (always with `force`). True when a new context is serving, False
        when the try failed (the old context stays), None for no change."""
        with self._lock:
            self.checked_at = time.time()
            signature = self._signature()
            if not force and signature == self._attempted:
                return None
            self._attempted = signature
            try:
                ctx, info = build_context(self.config)
            except TLSConfigError as err:
                self.error = str(err)
                self.error_at = self.checked_at
                self.key_matches = False if err.key_mismatch else None
                if self.context is not None:
                    print("cousin-console: https: the new certificate was not loaded, the"
                          " old one keeps serving: %s" % err, file=sys.stderr, flush=True)
                return False
            first = self.context is None
            self.context, self.info = ctx, info
            self.loaded_at = self.checked_at
            self.error = self.error_at = None
            self.key_matches = True
            if not first:
                self.reloads += 1
                print("cousin-console: https: certificate reloaded (%s, until %s)"
                      % (info.get("subject_cn") or ", ".join(info.get("sans") or ())
                         or self.config.cert_rel, info.get("not_after") or "?"),
                      flush=True)
            return True

    def poll(self):
        return self.reload()

    def _run(self):
        while not self._stop.wait(self.poll_seconds):
            try:
                self.poll()
            except Exception as err:  # noqa: BLE001 - the watcher must outlive one bad read
                print("cousin-console: https: certificate check failed: %s" % err,
                      file=sys.stderr, flush=True)

    def start(self):
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="console-tls-watch",
                                            daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def snapshot(self):
        """What may be shown: the serving certificate's public facts and the
        reload state. Never a byte of the key."""
        with self._lock:
            info = dict(self.info)
            expires = info.get("not_after_epoch")
            return dict(
                info,
                cert=self.config.cert_rel, key=self.config.key_rel,
                port=self.config.port, redirect_http=self.config.redirect_http,
                source=self.config.source,
                expired=(expires is not None and expires < time.time()),
                key_matches=self.key_matches,
                loaded_at=self.loaded_at, checked_at=self.checked_at,
                reloads=self.reloads, poll_seconds=self.poll_seconds,
                error=self.error, error_at=self.error_at)


# ---- the listener ----------------------------------------------------------

class TLSServer(ThreadingHTTPServer):
    """Accepts TCP like its parent and handshakes in the per-connection
    thread (finish_request), with the context the store holds now: a
    renewed certificate serves the next connection, and a client that
    never finishes its handshake times out alone."""

    daemon_threads = True
    handshake_timeout = HANDSHAKE_TIMEOUT

    def __init__(self, address, handler, store):
        self.store = store
        super().__init__(address, handler)

    def handle_error(self, request, client_address):
        # a browser that preconnects and hangs up, or drops a stream, ends
        # its TLS session without a close_notify: that is the client
        # leaving, not a fault worth a traceback in the journal
        if isinstance(sys.exc_info()[1], OSError):
            return
        super().handle_error(request, client_address)

    def finish_request(self, request, client_address):
        request.settimeout(self.handshake_timeout)
        try:
            conn = self.store.context.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError, ValueError):
            return       # the parent closes the raw socket
        try:
            conn.settimeout(None)
            self.RequestHandlerClass(conn, client_address, self)
        finally:
            try:
                conn.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            conn.close()
