"""Which parts of a home are secrets, for an export (export_home.py).

The file an export writes is read by whoever holds it, so what counts as
a secret is decided wide: one too many is named in the report and put
back by hand, one too few is given away. No list is complete. The rule,
which docs/operations.md ("Move a cousin") gives a person to check the
report against:

1. what `cousin.toml` or `.mcp.json` names under a credential's name,
   such as `token_file` or `key_path`;
2. everything in a folder of SECRET_DIRS (TOP_DIRS: at the top of the
   home), and where a link in it points to;
3. a file with one of SECRET_FILES' names or SECRET_PATHS' places;
4. `.mcp.json` and `.claude/settings*.json` (EMPTIED) are carried with
   every credential in them emptied; when one is a link, the file it
   points to is a secret as a whole;
5. a copy of one of those, one elsewhere, another tool's config of that
   kind, or a git config is a secret as a whole when it holds a
   credential or cannot be read.

A file has each name that a link gives it, or gives a folder above it,
besides its own: one that is a secret by any of them is one (`by_link`).
That holds for a link the export leaves out, too.

In those files a value is a credential when its name says so (`named`) or
its form does (`shaped`, `opaque`). A value that only names a variable
(`${X}`) is none, but `${X:-default}` is judged by its default; `$X` is one
only inside a longer text, where a shell reads it.

What someone typed into the chat, a note or the memory is carried as it
is; the docs say so."""
import bisect
import fnmatch
import functools
import json
import os
import re
import tomllib
from pathlib import Path

SECRET_DIRS = (".secrets", ".ssh", ".gnupg", ".aws", ".password-store", ".gcloud", ".azure",
               ".mcp-auth", ".config/gcloud")
TOP_DIRS = ("secrets", "credentials")
SECRET_FILES = (
    ".env", ".env[._-]*", "*.env", ".envrc", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass",
    ".my.cnf", ".git-credentials", ".htpasswd", ".credentials.json", ".claude.json", "auth.json",
    ".s3cfg", ".boto", ".terraformrc", "rclone.conf", "wg[0-9]*.conf", "cookies.txt", "*.cookies",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.ppk", "*.ovpn",
    "id_rsa", "id_dsa", "id_ecdsa*", "id_ed25519*",
    "*.token", "*.secret", "*.secrets", "*.password", "*.passwd",
    "token", "tokens", "secret", "password", "passphrase", "api[-_]key", "apikey",
    "*[-_]token", "*[-_]key", "*[-_]secret", "*[-_]password",
    "*[-_]token.txt", "*[-_]key.txt", "*[-_]secret.txt", "*password*.txt", "token.txt", "secret.txt",
    "token.json", "tokens.json", "token.pickle", "*[-_]token.json",
    "*[-_]secret.json", "secret.json", "secrets.json", "secrets.y*ml", "secrets.toml",
    "client_secret*.json", "service[-_]account*.json", "*credentials*.json",
    "credentials", "credentials.toml", "credentials.ini", "credentials.txt", "credentials.y*ml")
PUBLIC = ("*.pub", ".env.example", ".env.sample", ".env.template")
SECRET_PATHS = (".docker/config.json", ".kube/config", ".config/gh/hosts.yml", ".config/hub")
EMPTIED = (".mcp.json", ".claude/settings.json", ".claude/settings.local.json")
CONFIGS = (".mcp.json*", "mcp.json*", ".claude.json*", "opencode.json*",
           "claude_desktop_config.json*")
GIT_CONFIGS = ("config.worktree", ".gitconfig", ".gitmodules", "config")
_DEEPEST = max(rel.count("/") + 1 for rel in SECRET_DIRS + SECRET_PATHS + EMPTIED)

_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_SAYS = {"TOKEN", "TOKENS", "SECRET", "SECRETS", "PASSWORD", "PASSWORDS", "PASSWD", "PASSPHRASE",
         "PASS", "PWD", "KEY", "KEYS", "PAT", "AUTH", "AUTHORIZATION", "BEARER", "CREDENTIAL",
         "CREDENTIALS", "CREDS", "COOKIE", "COOKIES", "JWT", "DSN"}
_ENDS = ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "APIKEY")        # one word: APIKEY, accesstoken
_PLACE = {"FILE", "PATH", "DIR", "FOLDER", "SOCK", "SOCKET", "HOME"}
_ELSEWHERE = ("_command", "_env", "env_secrets")
_VARIABLE = re.compile(r"\$\{\w+(?::?-)?\}")
_IN_SHELL = re.compile(_VARIABLE.pattern + r"|\$[A-Za-z_]\w*")
_PLAIN = re.compile(r"\d{1,7}|true|false|yes|no|on|off|none|null", re.I)
_FORMS = re.compile(
    r"://[^/\s:@]*:[^/\s@]+@"                                  # a password in a URL
    r"|://[A-Za-z0-9_.-]{16,}@"                                 # a token as its user
    r"|\bsk-[\w-]{10,}|\bgh[pousr]_\w{16,}|\bgithub_pat_\w+|\bglpat-[\w-]{10,}|\bhf_\w{16,}"
    r"|\bxox[abeprs]-[\w-]+|\bAKIA[0-9A-Z]{12,}|\bAIza[\w-]{20,}"
    r"|\beyJ[\w-]{8,}\.[\w-]+|-----BEGIN [A-Z ]*PRIVATE KEY")
_BEARER = re.compile(r"\b(?:Bearer|Basic)\s+([^\s'\"]+)", re.I)
_QUERY = re.compile(r"[?&;]([\w.-]+)=([^&\s'\"]+)")
_ASSIGN = re.compile(r"(?:^|[\s;'\"(])-{0,2}([A-Za-z_][\w.-]*)(?:=|:\s+)['\"]?"
                     r"(?:(?:Bearer|Basic)\s+)?([^\s;'\"]+)")
_FLAG = re.compile(r"(?:^|\s)--?([A-Za-z][\w-]*)\s+['\"]?([^\s'\"-][^\s'\"]*)")
_RUN = re.compile(r"[A-Za-z0-9]{20,}")


def _words(name):
    return {word.upper() for word in _WORDS.findall(name)}


def named(name):
    """The name says credential: TOKEN, X-Auth, clientSecret, GITHUB_PAT."""
    words = _words(name)
    return bool(words & _SAYS) or any(word.endswith(_ENDS) for word in words)


def literal(value, variable=_VARIABLE):
    """There is more in it than variables: `Bearer ${X}` has nothing to hide."""
    rest = variable.sub("", value)
    return bool(re.sub(r"^\s*(Bearer|Basic|Token)\b", "", rest, flags=re.I).strip())


def _place(name):
    """The name says where a credential is: `token_file`, `key_path_2`, but
    not `home_token` or `file_server_password`."""
    words = [word for word in _WORDS.findall(name) if not word.isdigit()]
    return bool(words) and words[-1].upper() in _PLACE


def _path(name, value):
    """It says where something is, not what it is."""
    if _place(name) and value.startswith(("/", "~", "./", "../", "$")):
        return True
    return value.startswith(("/", "~/")) and os.path.exists(os.path.expanduser(value))


def shaped(text):
    """The text holds something with a credential's form, whatever its name."""
    if _FORMS.search(text) or any(literal(m, _IN_SHELL) and len(m) > 7
                                  for m in _BEARER.findall(text)):
        return True
    return any(named(name) and literal(value, _IN_SHELL) and not _PLAIN.fullmatch(value)
               and not _path(name, value)
               for pattern in (_QUERY, _ASSIGN, _FLAG) for name, value in pattern.findall(text))


def opaque(value):
    """A long run of letters and digits: a key no rule knows by name."""
    return not (value.startswith("/") and os.path.exists(value)) and any(
        re.search(r"\d", run) and re.search(r"[A-Za-z]", run) for run in _RUN.findall(value))


def by_name(name, value):
    """The name says that this value is a credential, and it can be one."""
    if not value or not literal(value) or not named(name) or _path(name, value):
        return False
    sure = _words(name) & {"PASSWORD", "PASSWD", "PASS", "PASSPHRASE", "SECRET"}
    return bool(sure) or not _PLAIN.fullmatch(value)


def holds(name, value):
    """This named value is a credential."""
    if not value or not literal(value):
        return False
    if named(name) and not _path(name, value):
        return by_name(name, value)
    return shaped(value) or opaque(value)


def empty(tree, label=""):
    """(tree with each credential emptied, [what was emptied], [the paths
    named under a credential's name]). The keys and the lengths of the
    lists stay, so `fill` can put them back."""
    names, paths = [], []

    def text(name, value, says):
        if named(name) and literal(value) and _path(name, value):
            paths.append(value)
        if holds(name, value):
            names.append("%s: %s" % (label, says) if label else says)
            return ""
        return value

    def items(values, name):
        out, flag = [], None
        for value in values:
            if not isinstance(value, str):
                out.append(walk(value, name))
                flag = None
                continue
            pair = re.match(r"(-{0,2}([A-Za-z_][\w.-]*)(?:=|:\s*))(.*)\Z", value, re.S)
            if flag and named(flag) and not value.startswith("-"):
                out.append(text(flag, value, "--" + flag))
            elif pair and named(pair[2]) and not pair[3].startswith("//"):
                out.append(pair[1] + text(pair[2], pair[3], pair[2]))
            else:
                out.append(text(name if named(name) else "", value, name))
            bare = re.fullmatch(r"--?([A-Za-z][\w-]*)", value)
            flag = bare[1] if bare else None
        return out

    def walk(value, name):
        if isinstance(value, dict):
            return {key: walk(child, str(key)) for key, child in value.items()}
        if isinstance(value, list):
            return items(value, name)
        return text(name, value, name) if isinstance(value, str) else value
    return walk(tree, label), names, paths


def emptied(rel, text):
    """One of EMPTIED as an export carries it: {"text", "names", "paths"},
    or None when it holds a credential in a place that cannot be emptied
    (a permission rule), so the file is a secret as a whole. ValueError
    when it does not parse."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("it is not a JSON object")
    names, paths, out = [], [], {}
    for key, value in data.items():
        if rel == ".mcp.json" and key == "mcpServers" and isinstance(value, dict):
            out[key] = {}
            for server, entry in value.items():
                out[key][server], more, files = empty(entry, str(server))
                names += more
                paths += files
            continue
        if rel != ".mcp.json" and key != "env":
            if shaped_anywhere(value):
                return None
            out[key] = value
            continue
        out[key], more, files = empty({key: value})
        out[key] = out[key][key]
        names += more
        paths += files
    return {"text": json.dumps(out, indent=2) + "\n" if names else text, "names": names,
            "paths": paths}


def shaped_anywhere(value):
    if isinstance(value, dict):
        return any(shaped_anywhere(child) for child in value.values())
    if isinstance(value, list):
        return any(shaped_anywhere(child) for child in value)
    return isinstance(value, str) and bool(_FORMS.search(value))


def fill(now, plain):
    """Put back what `empty` emptied: (`now` with it, the names filled,
    the names whose place is gone). A value someone wrote since stays."""
    bare, filled, gone = empty(plain)[0], [], []

    def walk(value, was, kept, name):
        if was == kept:
            return value
        if isinstance(was, dict):
            if not isinstance(value, dict):
                gone.append(name)
                return value
            for key in was:
                if was[key] == kept[key]:
                    continue
                if key in value:
                    value[key] = walk(value[key], was[key], kept[key], str(key))
                else:
                    gone.append(str(key))
            return value
        if isinstance(was, list):
            if not isinstance(value, list) or len(value) != len(was):
                gone.append(name)
                return value
            return [walk(*row, name) for row in zip(value, was, kept)]
        if value == kept:
            filled.append(name)
            return was
        return value
    return walk(now, plain, bare, ""), filled, gone


def _config_holds(path):
    """A config copy or another tool's config holds a credential, or
    cannot be read as one."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return True
    return bool(empty(data)[1])


def _git_config_holds(path):
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return True
    return bool(_FORMS.search(text)) or bool(
        re.search(r"(?im)^\s*(extraheader|password|token|oauthtoken)\s*=\s*\S", text))


@functools.lru_cache(maxsize=None)
def _one_of(patterns):
    return re.compile("|".join(fnmatch.translate(pattern) for pattern in patterns))


def _like(name, patterns):
    return bool(_one_of(patterns).match(name.lower()))


def secret_file(rel, path):
    """This file of the home is a secret by its name, its place or, for the
    configs, what is in it."""
    name = rel.rsplit("/", 1)[-1]
    if _like(name, PUBLIC):
        return False
    if _like(name, SECRET_FILES) or any(rel == p or rel.endswith("/" + p) for p in SECRET_PATHS):
        return True
    if rel in EMPTIED:
        return False
    if _like(name, CONFIGS) or ("/" + rel).rsplit("/", 2)[-2] == ".claude" and \
            _like(name, ("settings*.json*",)):
        return _config_holds(path)
    return name in GIT_CONFIGS and _git_config_holds(path)


def secret_dir(rel):
    return rel in TOP_DIRS or any(("/" + rel).endswith("/" + name) for name in SECRET_DIRS)


def inside(home, path):
    """`path` relative to the home, links followed, or None."""
    real, base = Path(os.path.realpath(path)), Path(os.path.realpath(home))
    return real.relative_to(base).as_posix() if real != base and real.is_relative_to(base) else None


def pointed_at(home, root, mcp_paths=()):
    """The files and folders of the home that something names as a secret:
    cousin.toml's keys such as `token_file`, a credential's path in
    .mcp.json."""
    out = set()

    def walk(value, name):
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, str(key))
        elif isinstance(value, list):
            for child in value:
                walk(child, name)
        elif isinstance(value, str) and value and named(name) and \
                not name.lower().endswith(_ELSEWHERE):
            for base in (home, root):
                out.add(inside(home, Path(base) / os.path.expanduser(value)))
    walk(tomllib.loads((Path(home) / "cousin.toml").read_text()), "")
    out.update(inside(home, Path(home) / os.path.expanduser(p)) for p in mcp_paths)
    return {rel for rel in out if rel and (Path(home) / rel).exists()}


def by_link(home, links, files):
    """What is a secret by a name that a link gives it: files of `files`,
    and folders. `links` has where each link leads in the home (None: out
    of it). A linked folder is looked through under the link's name, with
    the links in it."""
    out, seen, todo = set(), set(), list(links.items())
    own, files, inner = set(files), sorted(files), sorted(links)

    def under(folder, names):
        return names[bisect.bisect_left(names, folder + "/"):bisect.bisect_left(names, folder + "0")]

    while todo:
        name, real = todo.pop()
        parts = name.split("/")
        if real is None or any(secret_dir("/".join(parts[:n])) for n in range(1, len(parts) + 1)):
            out.add(real)
            continue
        key = (tuple(parts[-_DEEPEST:]), real)             # no other rule looks at more of the name
        if key in seen:
            continue
        seen.add(key)
        for rel in under(real, files) or [real] * (real in own):
            parts = (name + rel[len(real):]).split("/")
            if any(secret_dir("/".join(parts[:n])) for n in range(1, len(parts))) or \
                    secret_file("/".join(parts), Path(home) / rel):
                out.add(rel)
        todo += [(name + rel[len(real):], links[rel]) for rel in under(real, inner)]
    return out - {None}


def in_toml(home):
    """cousin.toml keys with a credential in them, by the key's name or the
    value's form. The framework reads none from there, so an export refuses
    rather than guesses. A key such as `token_file` says where one is,
    `token_command` how to get it, `token_env` and `env_secrets` which
    variable has it."""
    found = []

    def walk(value, where, name):
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, "%s.%s" % (where, key) if where else str(key), str(key))
        elif isinstance(value, list):
            for n, child in enumerate(value):
                walk(child, "%s[%d]" % (where, n), name)
        elif isinstance(value, str) and (_FORMS.search(value) or by_name(name, value) and not (
                _place(name) or name.lower().endswith(_ELSEWHERE))):
            found.append(where)
    walk(tomllib.loads((Path(home) / "cousin.toml").read_text()), "", "")
    return found
