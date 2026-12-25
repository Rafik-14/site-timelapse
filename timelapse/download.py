"""At the office: copies new photos from R2 into the photo folder.

    python -m timelapse.download          keep checking
    python -m timelapse.download --once   check once and stop
"""
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from . import config
from .capture import write_atomic
from .r2 import Bucket, R2Error

CHECK_SECONDS = 60
RECENT_DAYS = 14
FULL_CHECK_SECONDS = 24 * 3600
PHOTO = re.compile(r"\d{4}-\d{2}-\d{2}/\d{2}-\d{2}-\d{2}\.jpg")


class Downloader:
    def __init__(self, cfg):
        self.cfg, self.bucket = cfg, Bucket(cfg.r2)

    def _download(self, key):
        data = self.bucket.get(key)
        if not data.startswith(b"\xff\xd8"):
            print(f"[download] skipped {key}: not a JPEG", flush=True)
            return 0
        write_atomic(self.cfg.photos_dir / key, data)
        return 1

    def run_once(self, full=True):
        """A full check reads the whole list; a quick one only the last days."""
        count = 0
        for cam in self.cfg.cameras:
            prefix = f"{cam.id}/"
            after = "" if full else f"{prefix}{datetime.now() - timedelta(days=RECENT_DAYS):%Y-%m-%d}"
            wanted = []
            for key in self.bucket.list(prefix, after):
                name = key[len(prefix):]
                if name == "status.json":
                    write_atomic(self.cfg.photos_dir / key, self.bucket.get(key))
                elif PHOTO.fullmatch(name) and not (self.cfg.photos_dir / key).exists():
                    wanted.append(key)
            wanted.reverse()  # newest first
            with ThreadPoolExecutor(4) as pool:
                for start in range(0, len(wanted), 40):  # small groups, so an outage stops quickly
                    count += sum(pool.map(self._download, wanted[start:start + 40]))
        return count

    def report(self, error):
        state = {"checked_at": f"{datetime.now():%Y-%m-%dT%H:%M:%S}", "error": error}
        write_atomic(self.cfg.data_dir / "sync.json", json.dumps(state).encode())

    def run_forever(self):
        next_full = 0
        while True:
            error = None
            try:
                full = time.monotonic() >= next_full
                count = self.run_once(full)
                if full:
                    next_full = time.monotonic() + FULL_CHECK_SECONDS
                if count:
                    print(f"[download] {count} new photos", flush=True)
            except Exception as e:
                error = str(e) if isinstance(e, R2Error) else f"{type(e).__name__}: {e}"
                print(f"[download] {error}", flush=True)
            try:
                self.report(error)
            except OSError as e:
                print(f"[download] could not save the sync state: {e}", flush=True)
            time.sleep(CHECK_SECONDS)


def main():
    cfg = config.load()
    if not cfg.r2:
        raise SystemExit('config.json has no "r2" section. See SETUP-4G.md.')
    downloader = Downloader(cfg)
    if "--once" in sys.argv:
        print(f"[download] {downloader.run_once()} new photos")
        return
    try:
        downloader.run_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
