"""Builds videos. Python prepares each frame, FFmpeg encodes them."""
import json
import subprocess
import tempfile
import threading
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .db import photo_filter


def select_photos(db, recipe):
    where, args = photo_filter(recipe["camera"], recipe["start"], recipe["end"],
                               recipe["from_hour"], recipe["to_hour"])
    return db.all(f"SELECT * FROM photos WHERE {where} AND width IS NOT NULL ORDER BY taken_at", args)


def output_size(photos, wanted_width):
    """Never enlarges. Uses the shape of the largest photo, with even sides for H.264."""
    largest = max(photos, key=lambda p: p["width"])
    width = min(wanted_width, largest["width"])
    height = round(width * largest["height"] / largest["width"])
    return width // 2 * 2, height // 2 * 2


def make_frame(path, size, stamp=None):
    with Image.open(path) as img:
        img.draft("RGB", size)
        frame = img.convert("RGB")
    if frame.size != size:
        frame = ImageOps.pad(frame, size, Image.Resampling.LANCZOS)
    if stamp:
        font = ImageFont.load_default(size=max(14, size[1] // 30))
        d = ImageDraw.Draw(frame, "RGBA")
        margin = size[1] // 40
        box = d.textbbox((margin * 2, size[1] - margin * 2), stamp, font=font, anchor="ls")
        pad = margin // 2
        d.rectangle((box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad), fill=(0, 0, 0, 140))
        d.text((margin * 2, size[1] - margin * 2), stamp, font=font, anchor="ls", fill="white")
    return frame.tobytes()


def prepared_frames(cfg, photos, recipe, size, workers=4):
    """Frames in order, a few prepared ahead in parallel. None for a damaged photo."""
    def prepare(photo):
        stamp = f"{datetime.fromisoformat(photo['taken_at']):%d/%m/%Y  %H:%M}" if recipe["timestamp"] else None
        try:
            return make_frame(cfg.photos_dir / photo["path"], size, stamp)
        except OSError:
            return None

    with ThreadPoolExecutor(workers) as pool:
        waiting = deque()
        try:
            for photo in photos:
                waiting.append(pool.submit(prepare, photo))
                if len(waiting) >= workers * 2:  # keeps memory use small
                    yield waiting.popleft().result()
            while waiting:
                yield waiting.popleft().result()
        finally:
            for future in waiting:
                future.cancel()


def export(cfg, photos, recipe, target, on_progress=lambda fraction: None):
    """Write the MP4. Returns the number of frames; damaged photos are skipped."""
    size = output_size(photos, recipe["width"])
    fps = recipe["fps"]
    part = target.with_suffix(".part.mp4")
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [cfg.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(fps), "-i", "-"]
    if recipe["deflicker"]:
        command += ["-vf", "deflicker=size=7:mode=pm"]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(part)]
    written = 0
    with tempfile.TemporaryFile() as log:
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=log)
        except FileNotFoundError:
            raise RuntimeError(f"FFmpeg was not found ({cfg.ffmpeg}). Install it or set its path in config.json.")
        try:
            for i, frame in enumerate(prepared_frames(cfg, photos, recipe, size)):
                if frame is None:
                    continue
                process.stdin.write(frame)
                written += 1
                if i % 10 == 0:
                    on_progress(i / len(photos))
            process.stdin.close()
            code = process.wait()
        except (BrokenPipeError, OSError):  # FFmpeg stopped early; its log says why
            code = process.wait() or 1
        except BaseException:
            process.kill()
            process.wait()
            raise
        if code or not written:
            log.seek(0)
            detail = log.read().decode(errors="replace").strip()[-600:]
            part.unlink(missing_ok=True)
            raise RuntimeError(detail or "None of the photos could be read")
    part.replace(target)
    return written


class Exporter:
    """One background thread, one video at a time, waiting jobs kept in the database."""

    def __init__(self, cfg, db):
        self.cfg, self.db = cfg, db
        self.wake = threading.Event()
        self.stopping = False

    def path(self, video_id):
        return self.cfg.data_dir / "videos" / f"{video_id}.mp4"

    def start(self):
        self.db.run("UPDATE videos SET status = 'queued', progress = 0 WHERE status = 'running'")
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self.stopping = True
        self.wake.set()

    def _loop(self):
        while not self.stopping:
            self.wake.clear()
            while not self.stopping and self.run_next():
                pass
            self.wake.wait(30)

    def run_next(self):
        with self.db.connect() as c:
            job = c.execute("UPDATE videos SET status = 'running' WHERE id = "
                            "(SELECT id FROM videos WHERE status = 'queued' ORDER BY id LIMIT 1) "
                            "RETURNING *").fetchone()
        if not job:
            return False
        video_id, recipe = job["id"], json.loads(job["recipe"])
        try:
            photos = select_photos(self.db, recipe)
            if not photos:
                raise RuntimeError("No photos match this selection any more")
            target = self.path(video_id)
            frames = export(self.cfg, photos, recipe, target, lambda f: self.db.run(
                "UPDATE videos SET progress = ? WHERE id = ?", (f, video_id)))
            self.db.run("UPDATE videos SET status = 'done', progress = 1, frames = ?, seconds = ?, size = ?"
                        " WHERE id = ?", (frames, frames / recipe["fps"], target.stat().st_size, video_id))
        except Exception as e:
            traceback.print_exc()
            self.db.run("UPDATE videos SET status = 'failed', error = ? WHERE id = ?", (str(e), video_id))
        return True
