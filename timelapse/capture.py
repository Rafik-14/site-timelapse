"""Takes the photos. Runs on its own, with the standard library only.

    python -m timelapse.capture          keep taking photos on schedule
    python -m timelapse.capture --once   take one photo per camera and stop

Photos are saved as <photos_dir>/<camera>/<YYYY-MM-DD>/<HH-MM-SS>.jpg
"""
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta

from . import config

ATTEMPTS = 3


def fetch(cam, timeout=15):
    """Ask the camera for one JPEG. Handles digest (Hikvision default) and basic login."""
    passwords = urllib.request.HTTPPasswordMgrWithDefaultRealm()
    passwords.add_password(None, cam.url, cam.username, cam.password)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),  # cameras are on the local network
        urllib.request.HTTPDigestAuthHandler(passwords),
        urllib.request.HTTPBasicAuthHandler(passwords),
    )
    with opener.open(cam.url, timeout=timeout) as response:
        data = response.read()
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("the camera did not return a JPEG image")
    if b"\xff\xd9" not in data[-64:]:
        raise ValueError("the image is incomplete")
    return data


def write_atomic(path, data):
    """Readers never see a half-written file, even after a power cut."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with open(part, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, path)


def photo_path(photos_dir, camera_id, when):
    return photos_dir / camera_id / f"{when:%Y-%m-%d}" / f"{when:%H-%M-%S}.jpg"


def take_photo(cfg, cam, retry_delay=5):
    """Returns the saved path, or None. The result goes in status.json for the dashboard."""
    error = None
    path = None
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(retry_delay)
        when = datetime.now()
        try:
            data = fetch(cam)
            path = photo_path(cfg.photos_dir, cam.id, when)
            write_atomic(path, data)
            error = None
            break
        except Exception as e:  # any failure must leave the schedule running
            path, error = None, f"{type(e).__name__}: {e}"
    status = {"checked_at": f"{datetime.now():%Y-%m-%dT%H:%M:%S}", "error": error}
    try:
        write_atomic(cfg.photos_dir / cam.id / "status.json", json.dumps(status).encode())
    except OSError as e:
        print(f"[{cam.id}] could not write status: {e}", flush=True)
    print(f"[{cam.id}] {'saved ' + path.name if path else 'FAILED ' + error}", flush=True)
    return path


def next_slot(now, interval_minutes):
    """Next multiple of the interval, counted from midnight (10 min -> 10:00, 10:10...)."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    step = interval_minutes * 60
    slots = int((now - midnight).total_seconds() // step) + 1
    return min(midnight + timedelta(seconds=slots * step), midnight + timedelta(days=1))


def run_camera(cfg, cam):
    while True:
        slot = next_slot(datetime.now(), cam.interval_minutes)
        while (wait := (slot - datetime.now()).total_seconds()) > 0:
            time.sleep(min(wait, 30))  # short sleeps cope with clock changes
        if cam.active_hours[0] <= datetime.now().hour < cam.active_hours[1]:
            take_photo(cfg, cam)


def main():
    cfg = config.load()
    for cam in cfg.cameras:
        if not cam.url:
            raise SystemExit(f"Camera {cam.id} has no url in config.json")
    if "--once" in sys.argv:
        sys.exit(0 if all([take_photo(cfg, c) for c in cfg.cameras]) else 1)
    for cam in cfg.cameras:
        print(f"[{cam.id}] every {cam.interval_minutes} min, "
              f"{cam.active_hours[0]}:00 to {cam.active_hours[1]}:00", flush=True)
        threading.Thread(target=run_camera, args=(cfg, cam), daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
