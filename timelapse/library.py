"""Keeps the database in step with the photo folder. The folder is the source of truth."""
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from PIL import Image, ImageStat

DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
TOO_DARK = 45  # average brightness, 0 to 255
THUMB = (480, 480)


def sky_color(img):
    """Average colour of the top third: shows the light at that moment."""
    top = img.crop((0, 0, img.width, max(1, img.height // 3)))
    return "#%02x%02x%02x" % tuple(round(v) for v in ImageStat.Stat(top).mean[:3])


class Library:
    def __init__(self, cfg, db):
        self.cfg, self.db = cfg, db
        self.thumbs = cfg.data_dir / "thumbs"
        self._lock = threading.Lock()

    def thumb_path(self, photo_id):
        return self.thumbs / str(photo_id // 1000) / f"{photo_id}.jpg"

    def find_files(self):
        """{relative path: (camera, taken_at)} for each correctly named photo."""
        found = {}
        for cam in self.cfg.cameras:
            folder = self.cfg.photos_dir / cam.id
            if not folder.is_dir():
                continue
            for day in folder.iterdir():
                if not DAY.fullmatch(day.name) or not day.is_dir():
                    continue
                for file in day.glob("*.jpg"):
                    try:
                        when = datetime.strptime(f"{day.name} {file.stem}", "%Y-%m-%d %H-%M-%S")
                    except ValueError:
                        continue
                    found[f"{cam.id}/{day.name}/{file.name}"] = (cam.id, when.isoformat())
        return found

    def scan(self):
        """Add new photos and note the ones that vanished. Returns how many were added."""
        with self._lock:
            found = self.find_files()
            known = {r["path"]: r["missing"] for r in self.db.all("SELECT path, missing FROM photos")}
            # Vanished photos are only marked: a disconnected drive must not lose your edits.
            changed = [(int(p not in found), p) for p, missing in known.items() if missing != (p not in found)]
            if changed:
                with self.db.connect() as c:
                    c.executemany("UPDATE photos SET missing = ? WHERE path = ?", changed)
            new = sorted(set(found) - set(known))
            with ThreadPoolExecutor(4) as pool:
                for start in range(0, len(new), 100):  # show progress on large imports
                    batch = new[start:start + 100]
                    self._add(batch, found, list(pool.map(self._inspect, batch)))
            self._add_missing_colors()
            return len(new)

    def _add_missing_colors(self):
        """For libraries made before colours were stored."""
        updates = []
        for row in self.db.all("SELECT id FROM photos WHERE color IS NULL AND width IS NOT NULL"):
            try:
                with Image.open(self.thumb_path(row["id"])) as img:
                    updates.append((sky_color(img.convert("RGB")), row["id"]))
            except OSError:
                continue
        if updates:
            with self.db.connect() as c:
                c.executemany("UPDATE photos SET color = ? WHERE id = ?", updates)

    def _inspect(self, path):
        try:
            with Image.open(self.cfg.photos_dir / path) as img:
                size = img.size
                img.draft("RGB", (960, 960))
                img = img.convert("RGB")
                img.thumbnail(THUMB)
            brightness = ImageStat.Stat(img.convert("L")).mean[0]
            return size, brightness, "dark" if brightness < TOO_DARK else None, sky_color(img), img
        except Exception:  # damaged file: list it, but keep it out of videos
            return (None, None), None, "unreadable", None, None

    def _add(self, batch, found, results):
        with self.db.connect() as c:
            for path, (size, brightness, flag, color, thumb) in zip(batch, results):
                camera, taken_at = found[path]
                photo_id = c.execute(
                    "INSERT INTO photos (camera, taken_at, path, width, height, brightness, flag, color, hidden)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (camera, taken_at, path, *size, brightness, flag, color, int(flag == "unreadable")),
                ).lastrowid
                if thumb:
                    target = self.thumb_path(photo_id)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    thumb.save(target, "JPEG", quality=72)
