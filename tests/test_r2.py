import subprocess
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from botocore.auth import S3SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from fake_s3 import FakeS3

from timelapse import config, r2
from timelapse.download import Downloader
from timelapse.upload import Uploader

JPEG = b"\xff\xd8 photo \xff\xd9"
TODAY = date.today().isoformat()


@pytest.fixture
def cloud():
    server = FakeS3(page=3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def side(tmp_path, name, server, key="key"):
    settings = config.R2("photos", key, "secret", endpoint=f"http://127.0.0.1:{server.server_port}")
    return config.Config(tmp_path / name / "photos", tmp_path / name / "data", "ffmpeg",
                         (config.Camera("cam1", "Cam"),), settings)


def add(cfg, day, *times):
    for time in times:
        path = cfg.photos_dir / "cam1" / day / f"{time}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(JPEG + time.encode())


def photos(cfg):
    return sorted(p.relative_to(cfg.photos_dir).as_posix() for p in cfg.photos_dir.rglob("*.jpg"))


@pytest.mark.parametrize("method, path, query, body", [
    ("PUT", "/photos/cam1/2026-12-25/10-00-00.jpg", "", JPEG),
    ("GET", "/photos", "list-type=2&prefix=cam1%2F&start-after=cam1%2F2026-12-01", b""),
    ("GET", "/photos", "continuation-token=a%2Bb%3D%3D&list-type=2&prefix=cam1%2F", b"")])
def test_signature_matches_the_official_library(monkeypatch, method, path, query, body):
    now = datetime(2026, 12, 25, 10, 0, 0, tzinfo=timezone.utc)
    host = "abc.r2.cloudflarestorage.com"
    ours = r2.sign(method, path, query, host, body, "key", "secret", now)
    url = f"https://{host}{path}" + (f"?{query}" if query else "")
    request = AWSRequest(method, url, data=body, headers={"x-amz-content-sha256": ours["x-amz-content-sha256"]})
    signer = S3SigV4Auth(Credentials("key", "secret"), "s3", "auto")
    import botocore.auth
    for name in ("get_current_datetime",):
        if hasattr(botocore.auth, name):
            monkeypatch.setattr(botocore.auth, name, lambda *a, **k: now.replace(tzinfo=None))
    signer.add_auth(request)
    assert request.headers["X-Amz-Date"] == ours["x-amz-date"]
    assert request.headers["Authorization"] == ours["Authorization"]


def test_outage_then_recovery(tmp_path, cloud):
    site, office = side(tmp_path, "site", cloud), side(tmp_path, "office", cloud)
    add(site, "2026-12-01", "08-00-00", "08-10-00")
    add(site, TODAY, "08-00-00", "08-10-00", "08-20-00")
    (site.photos_dir / "cam1/status.json").write_text('{"error": null}')

    cloud.down = True
    with pytest.raises(r2.R2Error, match="cannot be reached"):
        Uploader(site).run_once()
    cloud.down = False
    # 4G drops again after the camera list, the status, two photos and their day list
    cloud.fail_after = 6
    with pytest.raises(r2.R2Error):
        Uploader(site).run_once()
    assert [k for k in cloud.puts if k.endswith(".jpg")] == [f"cam1/{TODAY}/08-20-00.jpg", f"cam1/{TODAY}/08-10-00.jpg"]

    cloud.fail_after = None
    restarted = Uploader(site)  # as after a power cut
    assert restarted.run_once() == 3
    assert restarted.run_once() == 0
    sent = [k for k in cloud.puts if k.endswith(".jpg")]
    assert len(sent) == len(set(sent)) == 5

    downloader = Downloader(office)
    assert downloader.run_once() == 5
    assert downloader.run_once() == 0
    assert photos(office) == photos(site)
    assert (office.photos_dir / "cam1/2026-12-01/08-10-00.jpg").read_bytes() == JPEG + b"08-10-00"
    assert (office.photos_dir / "cam1/status.json").exists()


def test_new_photo_on_a_finished_day_is_still_sent(tmp_path, cloud):
    site = side(tmp_path, "site", cloud)
    uploader = Uploader(site)
    add(site, TODAY, "08-00-00")
    assert uploader.run_once() == 1
    add(site, TODAY, "08-10-00")
    assert uploader.run_once() == 1


def test_quick_check_reads_recent_days_only(tmp_path, cloud):
    office = side(tmp_path, "office", cloud)
    recent = (date.today() - timedelta(days=5)).isoformat()
    cloud.objects = {"cam1/2020-01-01/08-00-00.jpg": JPEG, f"cam1/{recent}/08-00-00.jpg": JPEG,
                     "cam1/status.json": b'{"error": null}'}
    assert Downloader(office).run_once(full=False) == 1
    assert (office.photos_dir / "cam1/status.json").exists()
    assert Downloader(office).run_once(full=True) == 1


def test_unexpected_files_in_the_bucket_are_ignored(tmp_path, cloud):
    office = side(tmp_path, "office", cloud)
    cloud.objects = {"cam1/../../evil.jpg": JPEG, "cam1/2026-12-01/x.jpg": JPEG,
                     "cam1/2026-12-01/08-00-00.jpg": b"<html>"}
    assert Downloader(office).run_once() == 0
    assert photos(office) == [] and not list(tmp_path.rglob("evil.jpg"))


def test_wrong_key_is_explained(tmp_path, cloud):
    with pytest.raises(r2.R2Error, match="check the R2 keys"):
        Downloader(side(tmp_path, "office", cloud, key="wrong")).run_once()


def test_example_files_load_and_hide_secrets():
    root = Path(__file__).parent.parent
    for name in ("config.site.example.json", "config.office.example.json"):
        cfg = config.load(root / name)
        assert cfg.r2.endpoint.endswith(".r2.cloudflarestorage.com")
        assert "SECRET" not in repr(cfg) and "PASSWORD" not in repr(cfg)


def test_site_part_needs_only_pillow():
    code = "import sys, timelapse.site; print([m for m in ('fastapi','pydantic','httpx') if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=Path(__file__).parent.parent)
    assert out.stdout.strip() == "[]", out.stderr
