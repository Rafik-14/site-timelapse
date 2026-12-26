"""The files shared with the online dashboard: lists, thumbnails, and videos made on request."""
import io
import json
import shutil
import threading

import pytest
from fake_s3 import FakeS3
from PIL import Image

from timelapse import config, r2
from timelapse.online import VideoMaker
from timelapse.upload import Uploader

DAY = "2026-12-01"


@pytest.fixture
def cloud():
    server = FakeS3(page=3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def side(tmp_path, name, server):
    settings = config.R2("photos", "key", "secret", endpoint=f"http://127.0.0.1:{server.server_port}")
    return config.Config(tmp_path / name / "photos", tmp_path / name / "data", shutil.which("ffmpeg") or config.load().ffmpeg,
                         (config.Camera("cam1", "Cam", interval_minutes=5),), settings)


def add(cfg, time, color=(120, 160, 200), day=DAY):
    path = cfg.photos_dir / "cam1" / day / f"{time}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (640, 360), color).save(path)


def ask(cloud, video_id, hidden=(), **recipe):
    recipe = {"camera": "cam1", "start": DAY, "end": DAY, "from_hour": 0, "to_hour": 24, "fps": 10,
              "width": 1280, "timestamp": True, "deflicker": False, **recipe}
    cloud.objects[f".videos/{video_id}/request.json"] = json.dumps({"recipe": recipe, "hidden": list(hidden)}).encode()


def status(cloud, video_id):
    return json.loads(cloud.objects[f".videos/{video_id}/status.json"])


def test_lists_and_thumbnails_for_the_dashboard(tmp_path, cloud):
    site = side(tmp_path, "site", cloud)
    add(site, "08-10-00")
    add(site, "08-00-00", (5, 5, 5))
    (site.photos_dir / "cam1" / DAY / "08-20-00.jpg").write_bytes(b"\xff\xd8 damaged \xff\xd9")
    assert Uploader(site).run_once() == 3
    add(site, "08-30-00")
    assert Uploader(site).run_once() == 1  # after a restart, the list grows and keeps its lines
    times = json.loads(cloud.objects[f".index/cam1/{DAY}.json"])
    assert [t[:2] for t in times] == [["08-00-00", "dark"], ["08-10-00", None], ["08-20-00", "unreadable"], ["08-30-00", None]]
    assert times[1][2].startswith("#") and times[2][2] is None
    assert Image.open(io.BytesIO(cloud.objects[f".thumbs/cam1/{DAY}/08-10-00.jpg"])).size == (480, 270)
    assert f".thumbs/cam1/{DAY}/08-20-00.jpg" not in cloud.objects
    cameras = json.loads(cloud.objects[".index/cameras.json"])
    assert cameras["cameras"] == [{"id": "cam1", "name": "Cam", "interval_minutes": 5, "active_hours": [7, 18], "detection": False}]
    assert isinstance(cameras["utc_offset"], int)
    assert b"password" not in cloud.objects[".index/cameras.json"]


def test_photo_is_listed_only_after_it_is_stored(tmp_path, cloud):
    site = side(tmp_path, "site", cloud)
    add(site, "08-00-00")
    cloud.fail_after = 2  # camera list and photo, then the signal drops
    with pytest.raises(r2.R2Error):
        Uploader(site).run_once()
    assert not any(k.startswith(".index/cam1") for k in cloud.objects)
    cloud.fail_after = None
    assert Uploader(site).run_once() == 1
    assert f".index/cam1/{DAY}.json" in cloud.objects


def test_requested_video_is_built_and_sent(tmp_path, cloud):
    site, office = side(tmp_path, "site", cloud), side(tmp_path, "office", cloud)
    for time in ("06-50-00", "08-00-00", "08-10-00", "08-20-00", "08-30-00"):
        add(site, time)
    add(site, "08-00-00", day="2026-12-02")
    Uploader(site).run_once()
    ask(cloud, 5, hidden=[20261201081000], from_hour=7, to_hour=18)
    maker = VideoMaker(office)
    assert maker.run_once() == 1
    result = status(cloud, 5)
    assert result["status"] == "done" and result["frames"] == 3 and result["seconds"] == 0.3
    assert cloud.objects[".videos/5/video.mp4"][4:8] == b"ftyp"
    assert result["size"] == len(cloud.objects[".videos/5/video.mp4"])
    assert not list((office.data_dir / "online").iterdir())  # no copy left on the PC
    assert maker.run_once() == 0 and VideoMaker(office).run_once() == 0  # not built twice


def test_interrupted_video_is_built_again(tmp_path, cloud):
    site, office = side(tmp_path, "site", cloud), side(tmp_path, "office", cloud)
    add(site, "08-00-00")
    Uploader(site).run_once()
    ask(cloud, 6)
    cloud.objects[".videos/6/status.json"] = b'{"status": "running", "progress": 0.4}'
    assert VideoMaker(office).run_once() == 1
    assert status(cloud, 6)["status"] == "done"


def test_impossible_requests_are_explained(tmp_path, cloud):
    office = side(tmp_path, "office", cloud)
    ask(cloud, 7)
    ask(cloud, 8, camera="other")
    assert VideoMaker(office).run_once() == 0
    assert status(cloud, 7)["error"] == "No usable photos in this selection"
    assert "not in config.json" in status(cloud, 8)["error"]


def test_deleted_video_is_not_sent(tmp_path, cloud, monkeypatch):
    site, office = side(tmp_path, "site", cloud), side(tmp_path, "office", cloud)
    add(site, "08-00-00")
    Uploader(site).run_once()
    ask(cloud, 9)
    maker = VideoMaker(office)
    monkeypatch.setattr(maker, "exists", lambda video_id: False)
    assert maker.run_once() == 0
    assert ".videos/9/video.mp4" not in cloud.objects


def test_large_file_upload_is_signed_and_complete(tmp_path, cloud):
    big = tmp_path / "big.mp4"
    big.write_bytes(bytes(range(256)) * 20000)
    r2.Bucket(side(tmp_path, "office", cloud).r2).put_file(".videos/1/video.mp4", big, "video/mp4")
    assert cloud.objects[".videos/1/video.mp4"] == big.read_bytes()
