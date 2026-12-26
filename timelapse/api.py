"""The API, and the built dashboard.

    python -m uvicorn --factory timelapse.api:create_app --port 8000
"""
import json
import threading
import traceback
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import alerts, config
from .capture import write_atomic
from .db import Database, photo_filter
from .library import Library
from .video import Exporter, select_photos

SCAN_SECONDS = 10


class HideRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    hidden: bool


class Recipe(BaseModel):
    camera: str
    start: date
    end: date
    from_hour: int = Field(0, ge=0, le=23)
    to_hour: int = Field(24, ge=1, le=24)
    fps: int = Field(24, ge=1, le=60)
    width: int = Field(1920, ge=320, le=3840)
    timestamp: bool = True
    deflicker: bool = True

    @model_validator(mode="after")
    def check_order(self):
        if self.end < self.start:
            raise ValueError("The end date is before the start date")
        if self.to_hour <= self.from_hour:
            raise ValueError("The end hour must be after the start hour")
        return self


def camera_state(cam, last_photo, now):
    """online, late, resting (outside its hours) or waiting (no photo yet)."""
    if not last_photo:
        return "waiting"
    if not cam.active_hours[0] <= now.hour < cam.active_hours[1]:
        return "resting"
    opened = now.replace(hour=cam.active_hours[0], minute=0, second=0, microsecond=0)
    since = max(datetime.fromisoformat(last_photo), opened)
    allowed = timedelta(minutes=2 * cam.interval_minutes + 1)
    return "late" if now - since > allowed else "online"


def create_app(cfg=None, background=True):
    cfg = cfg or config.load()
    db = Database(cfg.data_dir / "timelapse.db")
    library, exporter = Library(cfg, db), Exporter(cfg, db)
    stop = threading.Event()

    def keep_scanning():
        while not stop.is_set():
            try:
                library.scan()
            except Exception:
                traceback.print_exc()
            stop.wait(SCAN_SECONDS)

    @asynccontextmanager
    async def lifespan(app):
        if background:
            threading.Thread(target=keep_scanning, daemon=True).start()
            exporter.start()
        yield
        stop.set()
        exporter.stop()

    app = FastAPI(title="Site timelapse", lifespan=lifespan)
    app.state.library, app.state.exporter = library, exporter
    # There is no login, so only answer requests addressed to this computer.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    def need_camera(camera_id):
        cam = cfg.camera(camera_id)
        if not cam:
            raise HTTPException(404, "Unknown camera")
        return cam

    def need_photo(photo_id):
        photo = db.one("SELECT * FROM photos WHERE id = ?", (photo_id,))
        if not photo:
            raise HTTPException(404, "Unknown photo")
        return photo

    @app.get("/api/me")
    def me():
        """The online dashboard answers this with the signed-in person's role."""
        return {"role": "admin", "online": False}

    @app.get("/api/cameras")
    def cameras():
        now, result = datetime.now(), []
        for cam in cfg.cameras:
            stats = db.one("SELECT COUNT(*) AS photos, MAX(taken_at) AS last_photo FROM photos"
                           " WHERE camera = ? AND missing = 0", (cam.id,))
            try:
                error = json.loads((cfg.photos_dir / cam.id / "status.json").read_text())["error"]
            except (OSError, ValueError, KeyError):
                error = None
            result.append({"id": cam.id, "name": cam.name, "interval_minutes": cam.interval_minutes,
                           "active_hours": cam.active_hours, "detection": cam.detection, **stats, "error": error,
                           "state": camera_state(cam, stats["last_photo"], now)})
        return result

    @app.get("/api/sync")
    def sync():
        """Result of the last check for new photos in R2, when R2 is used."""
        try:
            state = json.loads((cfg.data_dir / "sync.json").read_text())
        except (OSError, ValueError):
            state = {"checked_at": None, "error": None}
        return {"enabled": cfg.r2 is not None, **state}

    @app.get("/api/photos")
    def photos(camera: str, start: date | None = None, end: date | None = None,
               from_hour: int = Query(0, ge=0, le=23), to_hour: int = Query(24, ge=1, le=24),
               include_hidden: bool = False):
        need_camera(camera)
        where, args = photo_filter(camera, start, end, from_hour, to_hour, include_hidden)
        return db.all(f"SELECT id, taken_at, flag, color, hidden FROM photos WHERE {where} ORDER BY taken_at", args)

    @app.post("/api/photos/hide")
    def hide(body: HideRequest):
        with db.connect() as c:
            c.executemany("UPDATE photos SET hidden = ? WHERE id = ?", [(int(body.hidden), i) for i in body.ids])
        return {"ok": True}

    @app.get("/api/photos/{photo_id}/thumb")
    def thumb(photo_id: int):
        path = library.thumb_path(photo_id)
        if not path.exists():
            raise HTTPException(404, "No thumbnail")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/photos/{photo_id}/image")
    def image(photo_id: int):
        path = cfg.photos_dir / need_photo(photo_id)["path"]
        if not path.exists():
            raise HTTPException(404, "The photo file is missing")
        return FileResponse(path)

    @app.get("/api/alerts")
    def list_alerts(camera: str):
        folder = alerts.folder(cfg, need_camera(camera).id)
        status = alerts.read_json(folder / "status.json")
        if status:
            status["telegram"] = {"used": cfg.telegram is not None,
                                  "error": alerts.read_json(folder / "telegram.json", {}).get("error")}
        return {"alerts": alerts.recent(cfg, camera), "settings": alerts.settings(cfg, camera), "status": status}

    @app.get("/api/alerts/{name}/image")
    def alert_image(name: str, camera: str):
        path = alerts.folder(cfg, need_camera(camera).id) / f"{name}.jpg"
        if not alerts.describe(name) or not path.exists():
            raise HTTPException(404, "Unknown alert")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    @app.put("/api/alerts/settings")
    def save_alert_settings(camera: str, body: dict):
        need_camera(camera)
        try:
            new = alerts.check(body)
        except (ValueError, TypeError) as e:
            raise HTTPException(422, str(e))
        write_atomic(alerts.folder(cfg, camera) / "settings.json", json.dumps(new).encode())
        return new

    def public(video):
        return {**video, "recipe": json.loads(video["recipe"])}

    @app.get("/api/videos")
    def videos(camera: str):
        need_camera(camera)
        return [public(v) for v in db.all("SELECT * FROM videos WHERE camera = ? ORDER BY id DESC", (camera,))]

    @app.post("/api/videos", status_code=201)
    def create_video(recipe: Recipe):
        need_camera(recipe.camera)
        data = recipe.model_dump(mode="json")
        if not select_photos(db, data):
            raise HTTPException(422, "No photos in this selection")
        video_id = db.run("INSERT INTO videos (camera, created_at, recipe) VALUES (?, ?, ?)",
                          (recipe.camera, f"{datetime.now():%Y-%m-%dT%H:%M:%S}", json.dumps(data)))
        exporter.wake.set()
        return public(db.one("SELECT * FROM videos WHERE id = ?", (video_id,)))

    @app.get("/api/videos/{video_id}/file")
    def video_file(video_id: int, download: bool = False):
        video = db.one("SELECT * FROM videos WHERE id = ? AND status = 'done'", (video_id,))
        path = exporter.path(video_id)
        if not video or not path.exists():
            raise HTTPException(404, "This video is not available")
        r = json.loads(video["recipe"])
        return FileResponse(path, media_type="video/mp4",
                            filename=f"{r['camera']}_{r['start']}_{r['end']}.mp4",
                            content_disposition_type="attachment" if download else "inline")

    @app.delete("/api/videos/{video_id}")
    def delete_video(video_id: int):
        with db.connect() as c:
            gone = c.execute("DELETE FROM videos WHERE id = ? AND status != 'running'", (video_id,)).rowcount
        if not gone:
            raise HTTPException(409, "This video is still being built, or no longer exists")
        exporter.path(video_id).unlink(missing_ok=True)
        return {"ok": True}

    dist = config.ROOT / "dashboard" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
