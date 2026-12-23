"""What an exported cousin's file is made of, shared by the writer
(export_home.py) and the reader (import_home.py).

The file is a zip with a python shebang in front, so it runs:

  __main__.py             bundle_boot.py, the program it runs
  manifest.json           what is in it, from where, and what was left out
  framework.bundle        `git bundle` of the commit it was exported on
  home.tar.gz             the cousin's home
  harness-memory.tar.gz   the agent CLI's own memory folder, when it has one
  install.json            its rows and settings outside the home
  secrets.bin             its secrets, encrypted; only when asked for

Secrets are a tar.gz under AES-256-GCM, the key from a passphrase with
scrypt. `cryptography` comes with the `sdk` extra; it is imported only
here, and only when secrets are carried."""
import gzip
import hashlib
import io
import os
import sys
import tarfile
from pathlib import Path, PurePosixPath

FORMAT = 1
SUFFIX = ".pyz"
MAGIC = b"cousin-secrets-1\n"
SALT_BYTES, NONCE_BYTES = 16, 12
SCRYPT = {"length": 32, "n": 2 ** 17, "r": 8, "p": 1}
MIN_PASSPHRASE = 12

MAIN, MANIFEST, FRAMEWORK, HOME, HARNESS_MEMORY, INSTALL, SECRETS = (
    "__main__.py", "manifest.json", "framework.bundle", "home.tar.gz",
    "harness-memory.tar.gz", "install.json", "secrets.bin")
# only in the file a standby builds for its own promote (standby_mirror.py): as they are
PLAIN_SECRETS = "secrets.tar.gz"


# In an install that a file laid down (bundle_boot.py) until its first
# cousin is in. Inside .git: never part of the checkout.
FIRST = ".git/cousin-first-import"


class BundleError(Exception):
    pass


def _cipher(passphrase, salt):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    except ImportError:
        raise BundleError("secrets need the `cryptography` package, which the sdk extra brings:"
                          " pip install -e \".[mcp,sdk]\"")
    return AESGCM(Scrypt(salt=salt, **SCRYPT).derive(passphrase.encode("utf-8")))


def check_passphrase(passphrase):
    if len(passphrase or "") < MIN_PASSPHRASE:
        raise BundleError("the passphrase needs at least %d characters" % MIN_PASSPHRASE)
    return passphrase


def encrypt(data, passphrase):
    salt, nonce = os.urandom(SALT_BYTES), os.urandom(NONCE_BYTES)
    sealed = _cipher(check_passphrase(passphrase), salt).encrypt(nonce, data, MAGIC)
    return MAGIC + salt + nonce + sealed


def decrypt(blob, passphrase):
    head = len(MAGIC)
    if not blob.startswith(MAGIC):
        raise BundleError("%s is not in a format this version reads" % SECRETS)
    salt = blob[head:head + SALT_BYTES]
    nonce = blob[head + SALT_BYTES:head + SALT_BYTES + NONCE_BYTES]
    cipher = _cipher(passphrase, salt)
    from cryptography.exceptions import InvalidTag
    try:
        return cipher.decrypt(nonce, blob[head + SALT_BYTES + NONCE_BYTES:], MAGIC)
    except InvalidTag:
        raise BundleError("wrong passphrase, or the secrets in the file are damaged")


def read_passphrase_file(path):
    try:
        text = Path(path).read_text()
    except (OSError, UnicodeDecodeError) as err:
        raise BundleError("cannot read the passphrase file: %s" % err)
    return check_passphrase(text.splitlines()[0].strip() if text.strip() else "")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def tar_bytes(members):
    """A tar.gz in memory of {relative path: (bytes, mode)}. The same
    members make the same bytes: a sync to a standby compares them."""
    out = io.BytesIO()
    with gzip.GzipFile("", "wb", 9, out, mtime=0) as fh, tarfile.open(fileobj=fh, mode="w") as tf:
        for name, (data, mode) in sorted(members.items()):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), mode
            tf.addfile(info, io.BytesIO(data))
    return out.getvalue()


def check_member(name):
    """A tar member's path, relative and inside its folder, or BundleError."""
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise BundleError("refused: %r in the file leaves its folder" % name)
    return path


def extract(fileobj, into):
    """Unpack a tar.gz under `into`: files and folders, and links that stay
    inside. Anything else in it refuses the whole file. Returns the paths."""
    into = Path(into)
    names = []
    if not hasattr(tarfile, "data_filter"):
        raise BundleError("python %d.%d.%d cannot unpack this safely: use 3.11.4 or newer"
                          % sys.version_info[:3])
    try:
        with tarfile.open(fileobj=fileobj, mode="r:gz") as tf:
            for info in tf:
                check_member(info.name)
                tf.extract(info, into, filter="data")
                names.append(info.name)
    except tarfile.FilterError as err:
        raise BundleError("refused: %s" % err)
    except (tarfile.TarError, EOFError, gzip.BadGzipFile) as err:
        raise BundleError("cannot unpack: %s" % err)
    return names
