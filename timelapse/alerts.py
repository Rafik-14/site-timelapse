"""Files shared by the detector, the uploader and the dashboards. Standard library only.

photos/<camera>/alerts/
    settings.json                    when and where to watch
    status.json                      what the detector is doing now
    20261226021400_person-87.jpg     one alert: time, then what was seen and how sure (%)
"""
import json
import re
from datetime import datetime, timedelta

NAME = re.compile(r"(\d{14})((?:_(?:person|vehicle)-\d{1,3})+)")
DEFAULTS = {"enabled": True, "from_hour": 18, "to_hour": 6, "full_days": [4],  # Monday is 0: Friday
            "zone": [0, 0, 1, 1], "paused_until": 0}  # zone: left, top, right, bottom; pause: Unix seconds


def folder(cfg, camera_id):
    return cfg.photos_dir / camera_id / "alerts"


def is_number(value, low, high):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def check(raw):
    """Valid settings, or ValueError. The online dashboard applies the same rules."""
    s = {**DEFAULTS, **{k: v for k, v in raw.items() if k in DEFAULTS}}
    whole = all(isinstance(s[k], int) for k in ("from_hour", "to_hour"))
    if not isinstance(s["enabled"], bool) or not whole or not is_number(s["from_hour"], 0, 23) or not is_number(s["to_hour"], 0, 23):
        raise ValueError("The hours are not valid")
    if not isinstance(s["full_days"], list) or not all(d in range(7) for d in s["full_days"]):
        raise ValueError("The days are not valid")
    z = s["zone"]
    if not isinstance(z, list) or len(z) != 4 or not all(is_number(v, 0, 1) for v in z) or z[2] - z[0] < 0.02 or z[3] - z[1] < 0.02:
        raise ValueError("The zone is too small")
    if not is_number(s["paused_until"], 0, 1e11):
        raise ValueError("The pause is not valid")
    return s


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def settings(cfg, camera_id):
    try:
        return check(read_json(folder(cfg, camera_id) / "settings.json", {}))
    except (ValueError, AttributeError, TypeError):
        return dict(DEFAULTS)


def state(s, now):
    """watching, off, paused or resting (outside the chosen hours)."""
    if not s["enabled"]:
        return "off"
    if now.timestamp() < s["paused_until"]:
        return "paused"
    start, end, hour = s["from_hour"], s["to_hour"], now.hour
    if now.weekday() in s["full_days"] or start == end:
        return "watching"
    if start < end:
        return "watching" if start <= hour < end else "resting"
    return "watching" if hour >= start or hour < end else "resting"


def describe(name):
    """{"id", "at", "found"} of an alert file name, or None."""
    match = NAME.fullmatch(name)
    if not match:
        return None
    try:
        at = datetime.strptime(match[1], "%Y%m%d%H%M%S").isoformat()
    except ValueError:
        return None
    found = [part.split("-") for part in match[2][1:].split("_")]
    return {"id": name, "at": at, "found": [{"kind": k, "score": int(s)} for k, s in found]}


def recent(cfg, camera_id, days=90):
    """Newest first."""
    first = f"{datetime.now() - timedelta(days=days):%Y%m%d}"
    names = sorted((p.stem for p in folder(cfg, camera_id).glob("*.jpg") if p.stem >= first), reverse=True)
    return [a for a in map(describe, names) if a]


def sentence(alert):
    """Person and vehicle detected"""
    kinds = list(dict.fromkeys(f["kind"] for f in alert["found"]))
    return " and ".join(kinds).capitalize() + " detected"
