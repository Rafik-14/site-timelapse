"""On site: sends photos to R2. Anything not sent yet waits on disk. Standard library only."""
import time
from datetime import date

from .r2 import Bucket, R2Error

CHECK_SECONDS = 10


class Uploader:
    def __init__(self, cfg):
        self.cfg, self.bucket = cfg, Bucket(cfg.r2)
        self.sent = {}         # camera -> photos already in R2, kept in uploaded.txt
        self.finished = set()  # past days with nothing left to send
        self.status_sent = {}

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
        for day in sorted((d for d in folder.iterdir() if d.is_dir()), reverse=True):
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

    def run_once(self):
        """Send everything that is waiting. Raises R2Error when the connection fails."""
        count = 0
        for cam in self.cfg.cameras:
            self.send_status(cam.id)
            for path in self.pending(cam.id):
                name = f"{path.parent.name}/{path.name}"
                try:
                    data = path.read_bytes()
                except OSError as e:
                    print(f"[upload] skipped {name}: {e}", flush=True)
                    continue
                self.bucket.put(f"{cam.id}/{name}", data, "image/jpeg")
                # Recorded only after R2 confirms. A crash in between just sends it again.
                with open(self.ledger(cam.id), "a", encoding="ascii") as f:
                    f.write(name + "\n")
                self.already_sent(cam.id).add(name)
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
