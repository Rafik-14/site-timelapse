"""Settings. Standard library only: the capture script must run on small devices."""
import json
import os
import re
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Camera:
    id: str
    name: str
    url: str = ""  # not needed at the office
    username: str = ""
    password: str = field(default="", repr=False)
    interval_minutes: float = 10
    active_hours: tuple = (7, 18)  # from 07:00 up to 18:00
    detection: bool = False  # alerts for people and vehicles, see ALERTS.md


@dataclass(frozen=True)
class R2:
    bucket: str
    access_key_id: str
    secret_access_key: str = field(repr=False)
    account_id: str = ""
    endpoint: str = ""


@dataclass(frozen=True)
class Telegram:
    token: str = field(repr=False)
    chat_id: str


@dataclass(frozen=True)
class Config:
    photos_dir: Path
    data_dir: Path
    ffmpeg: str
    cameras: tuple
    r2: R2 | None = None
    telegram: Telegram | None = None

    def camera(self, camera_id):
        return next((c for c in self.cameras if c.id == camera_id), None)


def _camera(raw):
    cam = Camera(**{**raw, "active_hours": tuple(raw.get("active_hours", (7, 18)))})
    if not re.fullmatch(r"[A-Za-z0-9_-]+", cam.id):
        raise ValueError(f"Camera id {cam.id!r}: use only letters, numbers, - and _")
    if cam.interval_minutes <= 0:
        raise ValueError(f"Camera {cam.id}: interval_minutes must be above 0")
    if len(cam.active_hours) != 2 or not 0 <= cam.active_hours[0] < cam.active_hours[1] <= 24:
        raise ValueError(f"Camera {cam.id}: active_hours must look like [7, 18]")
    return cam


def _r2(raw):
    if not raw:
        return None
    r2 = R2(**{k: v.strip() for k, v in raw.items()})
    if not all((r2.bucket, r2.access_key_id, r2.secret_access_key, r2.account_id or r2.endpoint)):
        raise ValueError("r2: fill in account_id, bucket, access_key_id and secret_access_key")
    return replace(r2, endpoint=(r2.endpoint or f"https://{r2.account_id}.r2.cloudflarestorage.com").rstrip("/"))


def _telegram(raw):
    if not raw:
        return None
    telegram = Telegram(**{k: str(v).strip() for k, v in raw.items()})
    if not telegram.token or not telegram.chat_id:
        raise ValueError("telegram: fill in token and chat_id")
    return telegram


def load(path=None):
    path = Path(path or os.environ.get("TIMELAPSE_CONFIG") or ROOT / "config.json")
    if not path.exists():
        example = ROOT / "config.example.json"
        shutil.copy(example, path)
        print(f"Created {path} from the example (simulated camera).")
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    cameras = tuple(_camera(c) for c in raw["cameras"])
    if len({c.id for c in cameras}) != len(cameras):
        raise ValueError("Two cameras have the same id")
    base = path.resolve().parent
    return Config(
        photos_dir=base / raw.get("photos_dir", "photos"),
        data_dir=base / raw.get("data_dir", "data"),
        ffmpeg=raw.get("ffmpeg", "ffmpeg"),
        cameras=cameras,
        r2=_r2(raw.get("r2")),
        telegram=_telegram(raw.get("telegram")),
    )
