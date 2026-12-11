"""Minimal Moodle client.

Standard library only, on purpose: this has to run anywhere with no install.

Everything goes over Moodle's REST web service with a personal token, the
same one the Moodle mobile app uses. `workshop.py login` gets it and stores it
in CONFIG; MOODLE_URL and MOODLE_TOKEN in the environment override the file.
"""
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = "https://moodle.ensinolusofona.pt"
_CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
CONFIG = _CONFIG_HOME / "lusofona-moodle-reviewer" / "config.json"
# Where versions before 1.1, named deisi-moodle-reviewer, kept it.
OLD_CONFIG = _CONFIG_HOME / "deisi-moodle-reviewer" / "config.json"

# Display names, in the words of the Portuguese Moodle phases.
PHASES = {10: "configuração", 20: "submissão", 30: "avaliação", 40: "avaliação final",
          50: "fechado"}
PHASE_EVALUATION = 40


class MoodleError(RuntimeError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code  # Moodle's errorcode, when Moodle gave one


def load_config():
    if not CONFIG.exists() and OLD_CONFIG.exists():
        # Keep the teacher's token across the rename: move it, with its
        # owner-only permissions, and drop the old folder if now empty.
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        OLD_CONFIG.rename(CONFIG)
        os.chmod(CONFIG, 0o600)
        try:
            OLD_CONFIG.parent.rmdir()
        except OSError:
            pass
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}


def save_config(config):
    """Write the config readable by its owner only: it holds the token."""
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=1)
    os.chmod(CONFIG, 0o600)


def fetch_token(base, username, password):
    """A web service token for the mobile app service, from login/token.php.
    The password is sent to Moodle once and kept nowhere."""
    body = urllib.parse.urlencode({"username": username, "password": password,
                                   "service": "moodle_mobile_app"}).encode()
    req = urllib.request.Request(f"{base.rstrip('/')}/login/token.php", data=body)
    with urllib.request.urlopen(req, timeout=60) as response:
        result = json.load(response)
    if "token" not in result:
        raise MoodleError(f"o Moodle recusou o login: {result.get('error') or result}",
                          result.get("errorcode"))
    return result["token"]


def _flatten(prefix, value, out):
    """Encode nested lists/dicts the way Moodle's REST endpoint expects:
    data[0][name]=x&data[0][value]=y
    """
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}[{k}]" if prefix else str(k), v, out)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _flatten(f"{prefix}[{i}]", v, out)
    elif isinstance(value, bool):
        out[prefix] = "1" if value else "0"
    else:
        out[prefix] = value


class Moodle:
    def __init__(self, base=None, token=None):
        config = load_config()
        self.base = (base or os.environ.get("MOODLE_URL") or config.get("url")
                     or DEFAULT_URL).rstrip("/")
        self.token = token or os.environ.get("MOODLE_TOKEN") or config.get("token")
        if not self.token:
            raise MoodleError("ainda não há token do Moodle: corra primeiro `workshop.py login`")
        self._userid = None

    def ws(self, function, **params):
        payload = {"wstoken": self.token, "wsfunction": function,
                   "moodlewsrestformat": "json"}
        for key, value in params.items():
            _flatten(key, value, payload)
        req = urllib.request.Request(
            f"{self.base}/webservice/rest/server.php",
            data=urllib.parse.urlencode(payload).encode())
        with urllib.request.urlopen(req, timeout=120) as response:
            result = json.load(response)
        if isinstance(result, dict) and "exception" in result:
            if result.get("errorcode") == "invalidtoken":
                raise MoodleError("o token do Moodle é inválido ou foi revogado: "
                                  "corra de novo `workshop.py login`", "invalidtoken")
            raise MoodleError(f"{function}: {result.get('errorcode')}: {result.get('message')}",
                              result.get("errorcode"))
        return result

    @property
    def userid(self):
        if self._userid is None:
            self._userid = self.ws("core_webservice_get_site_info")["userid"]
        return self._userid

    def download(self, fileurl, dest):
        """Files referenced by the API need the token as a query parameter."""
        sep = "&" if "?" in fileurl else "?"
        url = fileurl + sep + urllib.parse.urlencode({"token": self.token})
        with urllib.request.urlopen(url, timeout=180) as response:
            dest.write_bytes(response.read())


# ------------------------------------------------------------------ rubric help

def rubric(form):
    """Describe the dimensions of an accumulative assessment form.

    Careful: grade__idx_N in form['fields'] is the dimension's MAXIMUM, not a
    value anyone awarded. The reviewer's own values live in form['current'].
    """
    fields = {f["name"]: f["value"] for f in form["fields"]}
    count = int(form["dimenssionscount"])  # Moodle's own spelling
    return [{
        "idx": i,
        "dimensionid": int(fields[f"dimensionid__idx_{i}"]),
        "max": float(fields[f"grade__idx_{i}"]),
        "weight": float(fields[f"weight__idx_{i}"]),
        "description": strip_html(fields.get(f"description__idx_{i}", "")),
    } for i in range(count)]


def assessment_grade(grades, dims):
    """The 0-100 grade Moodle's accumulative strategy gives these dimension
    grades: every dimension is normalised to its own maximum before weighting,
    so a 2-point dimension of weight 3 counts as much as a 6-point one.
    """
    total = sum(d["weight"] for d in dims)
    return 100 * sum(d["weight"] * g / d["max"] for g, d in zip(grades, dims)) / total


def current_grades(form):
    """The per-dimension grades and comments a reviewer actually gave, read
    from form['current'] of an assessment-mode definition. A dimension the
    reviewer never filled in is None.
    """
    current = {f["name"]: f["value"] for f in form.get("current", [])}
    count = int(form["dimenssionscount"])
    grades = []
    for i in range(count):
        value = current.get(f"grade__idx_{i}")
        grades.append(None if value in (None, "") else float(value))
    comments = [strip_html(current.get(f"peercomment__idx_{i}", ""))
                for i in range(count)]
    return grades, comments


# An <img> in a submission's online text; group 2 is its src.
IMG_SRC = re.compile(r"""(<img\b[^>]*?\bsrc\s*=\s*["'])([^"']+)(["'])""", re.I)


def has_online_text(sub):
    """Whether the online text holds anything: words, or only a pasted image."""
    content = sub.get("content") or ""
    return bool(strip_html(content) or IMG_SRC.search(content))


def submission_is_empty(sub):
    """No attached file and no online text: the student submitted nothing.
    Such a student is absent from the activity, which is not the same as a
    0, so the scripts report it as absent and never grade it."""
    return not (sub.get("attachmentfiles") or has_online_text(sub))


def strip_html(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()
