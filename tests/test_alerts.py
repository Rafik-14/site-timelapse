"""Detection rules, Telegram and the way alerts travel. The AI itself is replaced by a simple stand-in."""
import io
import json
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fake_s3 import FakeS3
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from timelapse import alerts, api, config, telegram, watch
from timelapse.upload import Uploader
from timelapse.vision import Scene

NIGHT = datetime(2026, 12, 1, 22, 0)  # a Tuesday


class FakeModel:
    """Calls every bright red block a person, and every blue one a vehicle."""
    size, score = 416, 0.7

    def find(self, img, least=0.3):
        found = []
        r, g, b = img.split()
        for kind, strong, weak in (("person", r, b), ("vehicle", b, r)):
            mask = Image.eval(strong, lambda v: 255 * (v > 180))
            mask.paste(0, mask=Image.eval(weak, lambda v: 255 * (v > 90)))
            if box := mask.getbbox():
                found.append((kind, self.score, box))
        return found


def scene_photo(*blocks, light=160, size=(1280, 720)):
    img = Image.new("RGB", size, (light, light, light))
    for x, y, color in blocks:
        ImageDraw.Draw(img).rectangle((x, y, x + 60, y + 150), fill=color)
    return img


RED, BLUE = (230, 30, 30), (30, 30, 230)


def jpeg(img):
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92)
    return out.getvalue()


@pytest.fixture
def cfg(tmp_path):
    cam = config.Camera("cam1", "Main site", detection=True)
    return config.Config(tmp_path / "photos", tmp_path / "data", "ffmpeg", (cam,), telegram=config.Telegram("123:t0ken", "42"))


def watcher(cfg, images):
    feed = iter(images)
    return watch.Watcher(cfg, cfg.cameras[0], FakeModel(), get=lambda cam, timeout: jpeg(next(feed)))


def save_settings(cfg, **changes):
    path = alerts.folder(cfg, "cam1") / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**alerts.DEFAULTS, **changes}))


@pytest.mark.parametrize("changes, when, expected", [
    ({}, NIGHT, "watching"),
    ({}, NIGHT.replace(hour=5), "watching"),
    ({}, NIGHT.replace(hour=6), "resting"),
    ({}, NIGHT.replace(hour=18), "watching"),
    ({}, datetime(2026, 12, 4, 12), "watching"),  # Friday
    ({"from_hour": 8, "to_hour": 12}, NIGHT.replace(hour=12), "resting"),
    ({"from_hour": 8, "to_hour": 12}, NIGHT.replace(hour=11), "watching"),
    ({"from_hour": 7, "to_hour": 7}, NIGHT.replace(hour=12), "watching"),
    ({"enabled": False}, NIGHT, "off"),
    ({"paused_until": NIGHT.timestamp() + 1}, NIGHT, "paused"),
    ({"paused_until": NIGHT.timestamp() - 1}, NIGHT, "watching"),
])
def test_when_it_watches(changes, when, expected):
    assert alerts.state(alerts.check(changes), when) == expected


def test_only_a_moving_object_seen_twice_counts():
    scene, empty = Scene(FakeModel()), scene_photo()
    assert not scene.confirmed(empty)
    assert not scene.confirmed(scene_photo((300, 300, RED)))      # first sight
    assert [f[0] for f in scene.confirmed(scene_photo((400, 300, RED)))] == ["person"]
    parked = Scene(FakeModel())
    for _ in range(5):
        assert not parked.confirmed(scene_photo((300, 300, BLUE)))  # it was there from the start
    assert parked.looks == 0


def test_one_certain_sighting_is_enough():
    scene = Scene(FakeModel())
    scene.model.score = 0.9
    scene.confirmed(scene_photo())
    assert scene.confirmed(scene_photo((300, 300, RED)))


def test_light_changes_and_zone():
    scene = Scene(FakeModel())
    for light in (160, 200, 60, 140):  # clouds, headlights, switch to night mode
        assert not scene.confirmed(scene_photo(light=light))
    assert scene.looks == 0
    scene = Scene(FakeModel(), zone=(0.5, 0, 1, 1))
    for x in (100, 200, 300, 400):
        assert not scene.confirmed(scene_photo((x, 300, RED)))  # walks outside the zone
    found = [scene.confirmed(scene_photo((x, 300, RED))) for x in (800, 900)]
    assert found[1]


def test_watcher_saves_one_alert_then_stays_quiet(cfg):
    save_settings(cfg)
    walk = [scene_photo()] + [scene_photo((100 + 120 * i, 300, RED)) for i in range(8)]
    w = watcher(cfg, walk)
    names = [w.step(NIGHT + timedelta(seconds=i)) for i in range(9)]
    assert [n for n in names if n] == ["20261201220002_person-70"]
    picture = Image.open(alerts.folder(cfg, "cam1") / "20261201220002_person-70.jpg")
    assert picture.size == (1280, 720)
    assert alerts.read_json(alerts.folder(cfg, "cam1") / "status.json")["state"] == "watching"
    # After the quiet time the next visit is reported again.
    w.get = lambda cam, timeout, feed=iter(walk): jpeg(next(feed))
    w.scene = None
    later = [w.step(NIGHT + timedelta(minutes=6, seconds=i)) for i in range(4)]
    assert sum(1 for n in later if n) == 1


def test_watcher_rests_by_day_and_reports_a_dead_camera(cfg):
    save_settings(cfg)
    status = alerts.folder(cfg, "cam1") / "status.json"
    w = watcher(cfg, [])
    assert w.step(NIGHT.replace(hour=12)) is None
    assert alerts.read_json(status)["state"] == "resting"

    def dead(cam, timeout):
        raise OSError("no route")
    w.get = dead
    for _ in range(watch.FAILURES):
        w.step(NIGHT)
    assert "does not answer" in alerts.read_json(status)["error"]


def test_missing_model_is_shown_and_stops_nothing(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(watch, "MODEL", tmp_path / "none.onnx")
    assert watch.start(cfg) is False
    assert "--install" in alerts.read_json(alerts.folder(cfg, "cam1") / "status.json")["error"]


class Bot(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append((self.path, body))
        code, answer = self.server.answer
        data = json.dumps(answer).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def bot():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Bot)
    server.calls, server.answer = [], (200, {"ok": True, "result": {}})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()


def add_alert(cfg, when, what="person-87", content=b"JPEG"):
    path = alerts.folder(cfg, "cam1") / f"{when:%Y%m%d%H%M%S}_{what}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path.stem


def test_telegram_sends_once_and_keeps_alerts_during_an_outage(cfg, bot):
    now = datetime.now()
    add_alert(cfg, now - timedelta(days=3))  # from before Telegram was set up
    add_alert(cfg, now - timedelta(hours=1), "vehicle-70")
    add_alert(cfg, now, "person-87_vehicle-60", b"THE PICTURE")
    offline = telegram.Sender(cfg, "http://127.0.0.1:1")
    with pytest.raises(telegram.TelegramError) as e:
        offline.run_once()
    assert "t0ken" not in str(e.value)
    bot.answer = (429, {"ok": False, "description": "Too Many Requests"})
    with pytest.raises(telegram.TelegramError):
        telegram.Sender(cfg, bot.url).run_once()
    bot.calls.clear()
    bot.answer = (200, {"ok": True, "result": {}})
    assert telegram.Sender(cfg, bot.url).run_once() == 2
    assert telegram.Sender(cfg, bot.url).run_once() == 0  # also after a restart
    (path, late), (_, fresh) = bot.calls
    assert path == "/bot123:t0ken/sendPhoto"
    assert b"Sent late" in late and b"Vehicle detected" in late
    assert b"Person and vehicle detected" in fresh and b"THE PICTURE" in fresh and b"Sent late" not in fresh


def test_telegram_refuses_one_picture_but_continues(cfg, bot):
    add_alert(cfg, datetime.now())
    bot.answer = (400, {"ok": False, "description": "Bad Request: IMAGE_PROCESS_FAILED"})
    assert telegram.Sender(cfg, bot.url).run_once() == 0
    assert telegram.Sender(cfg, bot.url).run_once() == 0
    assert len(bot.calls) == 1
    add_alert(cfg, datetime.now() + timedelta(seconds=1))
    bot.answer = (400, {"ok": False, "description": "Bad Request: chat not found"})
    with pytest.raises(telegram.TelegramError, match="chat id"):  # a setup mistake keeps the alert
        telegram.Sender(cfg, bot.url).run_once()


def test_alerts_go_up_and_settings_come_down(cfg):
    server = FakeS3(page=3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        r2 = config.R2("photos", "key", "secret", endpoint=f"http://127.0.0.1:{server.server_port}")
        site = config.Config(cfg.photos_dir, cfg.data_dir, "ffmpeg", cfg.cameras, r2, cfg.telegram)
        name = add_alert(cfg, datetime.now())
        watch.Watcher(cfg, cfg.cameras[0], None).write_status("watching")
        up = Uploader(site)
        assert up.run_once() == 0  # an alert is not a timelapse photo
        assert server.objects[f".alerts/cam1/{name}.jpg"] == b"JPEG"
        status = json.loads(server.objects[".alerts/cam1/status.json"])
        assert status["state"] == "watching" and status["telegram"] == {"used": True, "error": None}
        assert not any(k.startswith("cam1/alerts") or k.startswith(".thumbs") for k in server.objects)
        assert not any(b"123:t0ken" in v for v in server.objects.values())

        server.objects[".alerts/cam1/settings.json"] = json.dumps({**alerts.DEFAULTS, "from_hour": 21}).encode()
        up.run_once()
        assert alerts.settings(cfg, "cam1")["from_hour"] == 18  # not asked again yet
        up.settings_checked -= 301
        up.run_once()
        assert alerts.settings(cfg, "cam1")["from_hour"] == 21
        server.objects[".alerts/cam1/settings.json"] = b'{"from_hour": 99}'
        up.settings_checked = None
        up.run_once()
        assert alerts.settings(cfg, "cam1")["from_hour"] == 21  # nonsense is ignored
    finally:
        server.shutdown()


def test_local_dashboard(cfg):
    name = add_alert(cfg, datetime.now())
    with TestClient(api.create_app(cfg), base_url="http://localhost") as client:
        assert client.get("/api/cameras").json()[0]["detection"] is True
        time.sleep(0.3)
        assert client.get("/api/photos", params={"camera": "cam1"}).json() == []  # alerts are not photos
        data = client.get("/api/alerts", params={"camera": "cam1"}).json()
        assert [a["id"] for a in data["alerts"]] == [name] and data["status"] is None
        assert client.get(f"/api/alerts/{name}/image", params={"camera": "cam1"}).content == b"JPEG"
        assert client.get("/api/alerts/settings/image", params={"camera": "cam1"}).status_code == 404
        url, new = "/api/alerts/settings?camera=cam1", {**data["settings"], "from_hour": 20}
        assert client.put(url, json=new).json()["from_hour"] == 20
        assert alerts.settings(cfg, "cam1")["from_hour"] == 20
        for bad in ({"from_hour": 24}, {"from_hour": "8"}, {"full_days": [7]}, {"zone": [0.5, 0, 0.5, 1]}, {"enabled": 1}, {"paused_until": -1}):
            assert client.put(url, json={**new, **bad}).status_code == 422, bad


def test_secrets_stay_hidden(cfg):
    assert "t0ken" not in repr(cfg)
