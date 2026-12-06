"""Local command log (no values).

Contract: docs/contracts.md section 11."""
import datetime
import json
import os

import kstore
import sem_text

LOG_NAME = "knowledge.log"
MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 2                                  # knowledge.log.1 and knowledge.log.2
FIELDS = ("verb", "q", "members", "status", "ms", "code")   # the only keys ever written


def _log_path(base):
    """Path of the active log file inside the snapshot folder."""
    return os.path.join(base, LOG_NAME)


def _record(event):
    """Build the JSON record: time stamp plus the contract fields only, so no other key (secrets included) is written."""
    rec = {"t": datetime.datetime.now().strftime(kstore.ISO)}
    for key in FIELDS:
        if key not in event:
            continue
        value = event[key]
        if key == "q" and isinstance(value, str):
            value = sem_text.normalize(value)
        rec[key] = value
    return rec


def _rotate(path):
    """Shift the log files: active -> .1 -> .2, dropping the oldest backup."""
    oldest = "%s.%d" % (path, BACKUPS)
    if os.path.exists(oldest):
        os.remove(oldest)
    for n in range(BACKUPS - 1, 0, -1):
        src = "%s.%d" % (path, n)
        if os.path.exists(src):
            os.replace(src, "%s.%d" % (path, n + 1))
    os.replace(path, path + ".1")


def _needs_rotation(path):
    """True when the active log has reached the size cap."""
    return os.path.exists(path) and os.path.getsize(path) >= MAX_BYTES


def log(event, base=None):
    """Append one JSON line describing a command run; rotate at 5 MB. Never raises: a log problem must not break a command."""
    try:
        folder = base or kstore.base_dir()
        os.makedirs(folder, exist_ok=True)
        path = _log_path(folder)
        if _needs_rotation(path):
            _rotate(path)
        line = json.dumps(_record(event), ensure_ascii=False)
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        if new and os.name == "posix":
            os.chmod(path, 0o600)
    except (OSError, ValueError, TypeError):
        pass
