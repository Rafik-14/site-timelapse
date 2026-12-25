import json
import shutil
import sqlite3
import subprocess
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from timelapse import capture, config, simcam
from timelapse.api import camera_state, create_app


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def make_config(tmp_path, url="http://127.0.0.1:1/x", password="simulated"):
    cam = config.Camera("cam1", "Cam", url, "admin", password, 10, (7, 18))
    return config.Config(tmp_path / "photos", tmp_path / "data", "ffmpeg", (cam,))


def add_photo(cfg, day, time, color=(120, 140, 160), size=(640, 360)):
    path = cfg.photos_dir / "cam1" / day / f"{time}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


@pytest.fixture
def site(tmp_path):
    cfg = make_config(tmp_path)
    app = create_app(cfg, background=False)
    return cfg, app, TestClient(app, base_url="http://localhost")


def listing(client, **params):
    return client.get("/api/photos", params={"camera": "cam1", **params}).json()


# capture

def test_capture_logs_in_and_saves(tmp_path):
    server = serve(simcam.Handler)
    cfg = make_config(tmp_path, f"http://127.0.0.1:{server.server_port}{simcam.PATH}")
    path = capture.take_photo(cfg, cfg.cameras[0])
    server.shutdown()
    assert Image.open(path).size == (1920, 1080)
    assert json.loads((cfg.photos_dir / "cam1/status.json").read_text())["error"] is None


def test_wrong_password_is_reported(tmp_path):
    server = serve(simcam.Handler)
    cfg = make_config(tmp_path, f"http://127.0.0.1:{server.server_port}{simcam.PATH}", "wrong")
    assert capture.take_photo(cfg, cfg.cameras[0], retry_delay=0) is None
    server.shutdown()
    assert "401" in json.loads((cfg.photos_dir / "cam1/status.json").read_text())["error"]
    assert not list(cfg.photos_dir.rglob("*.jpg"))


@pytest.mark.parametrize("body", [b"<html>login</html>", b"\xff\xd8 cut off"])
def test_bad_images_are_never_saved(tmp_path, body):
    class Bad(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = serve(Bad)
    cfg = make_config(tmp_path, f"http://127.0.0.1:{server.server_port}/")
    assert capture.take_photo(cfg, cfg.cameras[0], retry_delay=0) is None
    server.shutdown()
    assert not list(cfg.photos_dir.rglob("*.jpg*"))


@pytest.mark.parametrize("now, minutes, expected", [
    ((10, 3, 20), 10, "10:10"), ((10, 10, 0), 10, "10:20"), ((23, 55, 0), 10, "00:00"), ((23, 50, 0), 7, "23:55")])
def test_schedule(now, minutes, expected):
    slot = capture.next_slot(datetime(2026, 12, 25, *now), minutes)
    assert f"{slot:%H:%M}" == expected


# library

def test_scan_flags_and_survives_missing_drive(site):
    cfg, app, client = site
    add_photo(cfg, "2026-12-01", "08-00-00")
    add_photo(cfg, "2026-12-01", "20-00-00", (5, 5, 5))
    add_photo(cfg, "2026-12-01", "09-00-00").write_bytes(b"\xff\xd8 broken")
    (cfg.photos_dir / "cam1/2026-12-01/notes.jpg").write_bytes(b"x")
    assert app.state.library.scan() == 3
    assert app.state.library.scan() == 0
    photos = listing(client, include_hidden=True)
    assert [p["flag"] for p in photos] == [None, "unreadable", "dark"]
    client.post("/api/photos/hide", json={"ids": [photos[0]["id"]], "hidden": True})

    cfg.photos_dir.rename(cfg.photos_dir.with_name("unplugged"))
    app.state.library.scan()
    assert listing(client, include_hidden=True) == []
    cfg.photos_dir.with_name("unplugged").rename(cfg.photos_dir)
    app.state.library.scan()
    assert listing(client, include_hidden=True)[0]["hidden"] == 1


def test_color_is_added_to_older_libraries(site):
    cfg, app, client = site
    add_photo(cfg, "2026-12-01", "08-00-00", (200, 100, 50))
    app.state.library.scan()
    with sqlite3.connect(cfg.data_dir / "timelapse.db") as c:
        c.execute("ALTER TABLE photos DROP COLUMN color")
    c.close()
    client = TestClient(create_app(cfg, background=False), base_url="http://localhost")
    client.app.state.library.scan()
    color = listing(client)[0]["color"]
    assert all(abs(int(color[i:i + 2], 16) - v) < 6 for i, v in ((1, 200), (3, 100), (5, 50)))


def test_date_and_hour_filters(site):
    cfg, app, client = site
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        for time in ("06-59-59", "07-00-00", "17-59-59", "18-00-00"):
            add_photo(cfg, day, time)
    app.state.library.scan()
    got = listing(client, start="2026-12-02", end="2026-12-03", from_hour=7, to_hour=18)
    assert [p["taken_at"][8:16] for p in got] == ["02T07:00", "02T17:59", "03T07:00", "03T17:59"]


# video

def probe(path):
    out = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-count_frames", "-show_entries",
                          "stream=width,height,nb_read_frames,codec_name,pix_fmt", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)["streams"][0]


@pytest.mark.parametrize("extras", [True, False])
def test_export(site, extras):
    cfg, app, client = site
    for m in range(12):
        # mixed sizes, one odd: the video must still have a single even size
        add_photo(cfg, "2026-12-01", f"10-{m:02}-00", size=(641, 361) if m == 3 else (640, 360))
    damaged = add_photo(cfg, "2026-12-01", "11-00-00")
    app.state.library.scan()
    damaged.write_bytes(b"\xff\xd8 broken later")
    hidden = listing(client)[0]["id"]
    client.post("/api/photos/hide", json={"ids": [hidden], "hidden": True})
    recipe = {"camera": "cam1", "start": "2026-12-01", "end": "2026-12-01", "fps": 10,
              "timestamp": extras, "deflicker": extras}
    video = client.post("/api/videos", json=recipe).json()
    assert app.state.exporter.run_next()
    done = client.get("/api/videos", params={"camera": "cam1"}).json()[0]
    assert (done["status"], done["frames"]) == ("done", 11), done["error"]
    info = probe(app.state.exporter.path(video["id"]))
    assert info == {"codec_name": "h264", "pix_fmt": "yuv420p", "width": 640, "height": 360, "nb_read_frames": "11"}
    part = client.get(f"/api/videos/{video['id']}/file", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206
    assert client.delete(f"/api/videos/{video['id']}").status_code == 200
    assert not app.state.exporter.path(video["id"]).exists()


def test_export_failure_is_shown(site):
    cfg, app, client = site
    add_photo(cfg, "2026-12-01", "10-00-00")
    app.state.library.scan()
    app.state.exporter.cfg = config.Config(cfg.photos_dir, cfg.data_dir, "no-such-ffmpeg", cfg.cameras)
    client.post("/api/videos", json={"camera": "cam1", "start": "2026-12-01", "end": "2026-12-01"})
    app.state.exporter.run_next()
    video = client.get("/api/videos", params={"camera": "cam1"}).json()[0]
    assert video["status"] == "failed" and "FFmpeg was not found" in video["error"]


# API

def test_bad_requests(site):
    _, _, client = site
    ok = {"camera": "cam1", "start": "2026-12-01", "end": "2026-12-02"}
    assert client.post("/api/videos", json=ok).status_code == 422  # no photos
    assert client.post("/api/videos", json={**ok, "end": "2026-11-01"}).status_code == 422
    assert client.post("/api/videos", json={**ok, "camera": "../x"}).status_code == 404
    assert client.get("/api/cameras", headers={"Host": "evil.example"}).status_code == 400


def test_camera_listing_hides_password(site):
    text = site[2].get("/api/cameras").text
    assert "simulated" not in text and '"state":"waiting"' in text


@pytest.mark.parametrize("last, now, state", [
    (None, "10:00", "waiting"), ("2026-12-25T09:50:00", "10:00", "online"),
    ("2026-12-25T09:00:00", "10:00", "late"), ("2026-12-24T17:50:00", "07:05", "online"),
    ("2026-12-24T17:50:00", "08:00", "late"), ("2026-12-25T17:50:00", "22:00", "resting")])
def test_camera_state(tmp_path, last, now, state):
    cam = make_config(tmp_path).cameras[0]
    assert camera_state(cam, last, datetime.fromisoformat(f"2026-12-25T{now}:00")) == state
