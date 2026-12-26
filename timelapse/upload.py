"""On site: sends photos to R2. Anything not sent yet waits on disk.

For each photo the online dashboard also gets a thumbnail (.thumbs/) and a line in the list of
that day (.index/): [time, flag, sky colour].
"""
import io
import json
import time
from datetime import date, datetime

from . import alerts
from .capture import write_atomic
from .photo import inspect
from .r2 import Bucket, R2Error

CHECK_SECONDS = 10
SETTINGS_SECONDS = 5 * 60  # how often to ask for new alert settings: each time costs a little data


class Uploader:
    def __init__(self, cfg):
        self.cfg, self.bucket = cfg, Bucket(cfg.r2)
        self.sent = {}         # camera -> photos already in R2, kept in uploaded.txt
        self.finished = set()  # past days with nothing left to send
        self.status_sent = {}
        self.cameras_sent = None
        self.settings_checked = None
        self.alerts_sent = {}  # camera -> last alert status sent, and when

    def ledger(self, camera_id):
        return self.cfg.photos_dir / camera_id / "uploaded.txt"

    def already_sent(self, camera_id):
        if camera_id not in self.sent:
            try:
                self.sent[camera_id] = set(self.ledger(camera_id).read_text().split())
            except FileNotFoundError:
                self.sent[camera_id] = set()
        return self.sent[camera_id]

    def pending(self, camera_id):
        """Newest first, so the dashboard is current again as soon as 4G returns."""
        folder = self.cfg.photos_dir / camera_id
        if not folder.is_dir():
            return
        sent, today = self.already_sent(camera_id), date.today().isoformat()
        for day in sorted((d for d in folder.iterdir() if d.is_dir() and d.name not in ("index", "alerts")), reverse=True):
            if day in self.finished:
                continue
            waiting = [p for p in sorted(day.glob("*.jpg"), reverse=True) if f"{day.name}/{p.name}" not in sent]
            if not waiting and day.name < today:
                self.finished.add(day)
            yield from waiting

    def send_status(self, camera_id):
        """Lets the dashboard say why photos stopped, for example a camera without power."""
        try:
            data = (self.cfg.photos_dir / camera_id / "status.json").read_bytes()
        except FileNotFoundError:
            return
        if data != self.status_sent.get(camera_id):
            self.bucket.put(f"{camera_id}/status.json", data, "application/json")
            self.status_sent[camera_id] = data

    def send_cameras(self):
        """Names and hours for the online dashboard, and the site's time zone."""
        offset = round(datetime.now().astimezone().utcoffset().total_seconds() / 60)
        data = json.dumps({"utc_offset": offset, "cameras": [
            {"id": c.id, "name": c.name, "interval_minutes": c.interval_minutes,
             "active_hours": c.active_hours, "detection": c.detection} for c in self.cfg.cameras]}).encode()
        if data != self.cameras_sent:
            self.bucket.put(".index/cameras.json", data, "application/json")
            self.cameras_sent = data

    def sync_alerts(self, cam):
        """Alerts go first, then the detector's state. Settings come back from the dashboard."""
        folder, sent = alerts.folder(self.cfg, cam.id), self.already_sent(cam.id)
        for path in sorted(folder.glob("*.jpg"), reverse=True):
            name = f"alerts/{path.name}"
            if name not in sent and alerts.describe(path.stem):
                self.bucket.put(f".alerts/{cam.id}/{path.name}", path.read_bytes(), "image/jpeg")
                self.record(cam.id, name)
        status = alerts.read_json(folder / "status.json")
        if status:
            status["telegram"] = {"used": self.cfg.telegram is not None,
                                  "error": alerts.read_json(folder / "telegram.json", {}).get("error")}
            known = {k: v for k, v in status.items() if k != "checked_at"}
            old, when = self.alerts_sent.get(cam.id, (None, 0))
            if known != old or status["checked_at"] - when >= SETTINGS_SECONDS:
                self.bucket.put(f".alerts/{cam.id}/status.json", json.dumps(status).encode(), "application/json")
                self.alerts_sent[cam.id] = known, status["checked_at"]

    def fetch_settings(self):
        if self.settings_checked and time.monotonic() - self.settings_checked < SETTINGS_SECONDS:
            return
        for cam in self.cfg.cameras:
            if not cam.detection:
                continue
            try:
                new = alerts.check(json.loads(self.bucket.get(f".alerts/{cam.id}/settings.json")))
            except R2Error as e:
                if e.code != "NoSuchKey":  # nothing chosen yet
                    raise
                continue
            except (ValueError, AttributeError, TypeError) as e:
                print(f"[upload] alert settings ignored: {e}", flush=True)
                continue
            if new != alerts.settings(self.cfg, cam.id):
                write_atomic(alerts.folder(self.cfg, cam.id) / "settings.json", json.dumps(new).encode())
                print(f"[upload] {cam.id}: new alert settings", flush=True)
        self.settings_checked = time.monotonic()

    def record(self, camera_id, name):
        with open(self.ledger(camera_id), "a", encoding="ascii") as f:
            f.write(name + "\n")
        self.already_sent(camera_id).add(name)

    def send_photo(self, camera_id, day, time_name, data):
        """The day's list goes last, so the dashboard never lists a photo it cannot show."""
        self.bucket.put(f"{camera_id}/{day}/{time_name}.jpg", data, "image/jpeg")
        _, _, flag, color, thumb = inspect(io.BytesIO(data))
        if thumb:
            out = io.BytesIO()
            thumb.save(out, "JPEG", quality=72)
            self.bucket.put(f".thumbs/{camera_id}/{day}/{time_name}.jpg", out.getvalue(), "image/jpeg")
        path = self.cfg.photos_dir / camera_id / "index" / f"{day}.json"
        try:
            entries = {e[0]: e for e in json.loads(path.read_text())}
        except (FileNotFoundError, ValueError):
            entries = {}
        entries[time_name] = [time_name, flag, color]
        index = json.dumps([entries[k] for k in sorted(entries)], separators=(",", ":")).encode()
        write_atomic(path, index)
        self.bucket.put(f".index/{camera_id}/{day}.json", index, "application/json")

    def run_once(self):
        """Send everything that is waiting. Raises R2Error when the connection fails."""
        count = 0
        self.send_cameras()
        for cam in self.cfg.cameras:
            if cam.detection:
                self.sync_alerts(cam)
        self.fetch_settings()
        for cam in self.cfg.cameras:
            self.send_status(cam.id)
            for path in self.pending(cam.id):
                if cam.detection:
                    self.sync_alerts(cam)  # an alert must not wait behind old photos
                name = f"{path.parent.name}/{path.name}"
                try:
                    data = path.read_bytes()
                except OSError as e:
                    print(f"[upload] skipped {name}: {e}", flush=True)
                    continue
                self.send_photo(cam.id, path.parent.name, path.stem, data)
                # Recorded only after R2 confirms. A crash in between just sends it again.
                self.record(cam.id, name)
                count += 1
        return count

    def run_forever(self):
        last_error = None
        while True:
            delay = CHECK_SECONDS
            try:
                count = self.run_once()
                if count or last_error:
                    print(f"[upload] {count} sent, nothing waiting", flush=True)
                last_error = None
            except Exception as e:  # keep going whatever happens; photos stay on disk
                delay = 30
                message = str(e) if isinstance(e, R2Error) else f"{type(e).__name__}: {e}"
                if message != last_error:
                    print(f"[upload] {message}. Photos are kept and will be sent later.", flush=True)
                last_error = message
            time.sleep(delay)
