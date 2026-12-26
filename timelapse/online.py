"""At the office: builds the videos asked for in the online dashboard.

The dashboard leaves .videos/<id>/request.json in R2. This adds video.mp4 and status.json next to it.

    python -m timelapse.online
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from PIL import Image

from . import config
from .capture import write_atomic
from .r2 import Bucket, R2Error
from .video import export

CHECK_SECONDS = 15
PROGRESS_SECONDS = 5
REQUEST = re.compile(r"\.videos/(\d+)/request\.json")
PHOTO = re.compile(r"(\d{4}-\d{2}-\d{2})/(\d{2})-(\d{2})-(\d{2})\.jpg")


class Deleted(Exception):
    """The video was deleted in the dashboard while it was being built."""


class VideoMaker:
    def __init__(self, cfg):
        self.cfg, self.bucket = cfg, Bucket(cfg.r2)
        self.finished = set()

    def exists(self, video_id):
        key = f".videos/{video_id}/request.json"
        return key in self.bucket.list(key)

    def set_status(self, video_id, **status):
        self.bucket.put(f".videos/{video_id}/status.json", json.dumps(status).encode(), "application/json")

    def waiting(self):
        """Oldest first. A video left half done by a restart is built again."""
        keys = set(self.bucket.list(".videos/"))
        for video_id in sorted(int(m[1]) for m in map(REQUEST.fullmatch, keys) if m):
            if video_id in self.finished:
                continue
            key = f".videos/{video_id}/status.json"
            if key in keys and json.loads(self.bucket.get(key))["status"] in ("done", "failed"):
                self.finished.add(video_id)
                continue
            yield video_id

    def _fetch(self, key):
        path = self.cfg.photos_dir / key
        if not path.exists():
            data = self.bucket.get(key)
            if data.startswith(b"\xff\xd8"):
                write_atomic(path, data)
        try:
            with Image.open(path) as img:
                return img.size
        except OSError:
            return None

    def select(self, recipe, hidden):
        """The photos the dashboard showed for this selection, copied here if needed."""
        prefix, hidden, wanted = f"{recipe['camera']}/", set(hidden), []
        for key in self.bucket.list(prefix, prefix + recipe["start"]):
            match = PHOTO.fullmatch(key[len(prefix):])
            if not match:
                continue
            day, hour, minute, second = match.groups()
            if day > recipe["end"]:
                break
            number = int(day.replace("-", "") + hour + minute + second)
            if recipe["from_hour"] <= int(hour) < recipe["to_hour"] and number not in hidden:
                wanted.append((key, f"{day}T{hour}:{minute}:{second}"))
        with ThreadPoolExecutor(4) as pool:
            sizes = list(pool.map(self._fetch, [key for key, _ in wanted]))
        return [{"path": key, "taken_at": taken_at, "width": size[0], "height": size[1]}
                for (key, taken_at), size in zip(wanted, sizes) if size]

    def build(self, video_id):
        request = json.loads(self.bucket.get(f".videos/{video_id}/request.json"))
        recipe = request["recipe"]
        if not self.cfg.camera(recipe["camera"]):
            raise RuntimeError(f"Camera {recipe['camera']} is not in config.json on the office computer")
        self.set_status(video_id, status="running", progress=0)
        photos = self.select(recipe, request["hidden"])
        if not photos:
            raise RuntimeError("No usable photos in this selection")
        last = time.monotonic()

        def progress(fraction):
            nonlocal last
            if time.monotonic() - last >= PROGRESS_SECONDS:
                last = time.monotonic()
                try:
                    if not self.exists(video_id):
                        raise Deleted
                    self.set_status(video_id, status="running", progress=round(fraction, 3))
                except R2Error:
                    pass  # a short cut must not lose the work done so far

        target = self.cfg.data_dir / "online" / f"{video_id}.mp4"
        try:
            frames = export(self.cfg, photos, recipe, target, progress)
            if not self.exists(video_id):
                raise Deleted
            self.bucket.put_file(f".videos/{video_id}/video.mp4", target, "video/mp4")
            self.set_status(video_id, status="done", progress=1, frames=frames,
                            seconds=frames / recipe["fps"], size=target.stat().st_size)
        finally:
            target.unlink(missing_ok=True)

    def run_once(self):
        """Build everything that is waiting. Raises R2Error when the connection fails."""
        count = 0
        for video_id in list(self.waiting()):
            print(f"[online] building video {video_id}", flush=True)
            try:
                self.build(video_id)
                count += 1
            except R2Error:
                raise  # connection problem: try the same video again later
            except Deleted:
                print(f"[online] video {video_id} was deleted", flush=True)
            except Exception as e:
                print(f"[online] video {video_id} failed: {type(e).__name__}: {e}", flush=True)
                self.set_status(video_id, status="failed", progress=0, error=str(e))
        return count

    def run_forever(self):
        last_error = None
        while True:
            try:
                self.run_once()
                last_error = None
            except Exception as e:
                message = str(e) if isinstance(e, R2Error) else f"{type(e).__name__}: {e}"
                if message != last_error:
                    print(f"[online] {datetime.now():%H:%M} {message}. Trying again.", flush=True)
                last_error = message
            time.sleep(CHECK_SECONDS)


def main():
    cfg = config.load()
    if not cfg.r2:
        raise SystemExit('config.json has no "r2" section. See SETUP-4G.md.')
    try:
        VideoMaker(cfg).run_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
