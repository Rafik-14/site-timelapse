"""A pretend Hikvision camera: same address path and digest login, drawn images.

    python -m timelapse.simcam                 serve images on 127.0.0.1:8090
    python -m timelapse.simcam --demo 10       fill the library with 10 past days
"""
import hashlib
import io
import math
import random
import re
import secrets
import sys
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw, ImageEnhance

from . import capture, config

PATH = "/ISAPI/Streaming/channels/1/picture"
REALM, USER, PASSWORD = "simcam", "admin", "simulated"
W, H, GROUND = 1920, 1080, 860


def draw(when, progress):
    """One frame. The same time and progress always give the same image."""
    rnd = random.Random(when.isoformat())
    hour = when.hour + when.minute / 60
    light = max(0.04, math.sin(math.pi * min(max((hour - 5.5) / 14, 0), 1)) ** 0.6)
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(0, GROUND, 4):
        t = y / GROUND
        d.rectangle((0, y, W, y + 4), fill=(int(110 + 95 * t), int(160 + 55 * t), int(205 + 20 * t)))
    for i in range(5):  # clouds drift through the day
        x = (i * 430 + hour * 90 + when.toordinal() * 137) % (W + 400) - 200
        y = 110 + 55 * (i % 3)
        for dx, r in ((-70, 34), (0, 52), (70, 38)):
            d.ellipse((x + dx - r * 1.6, y - r, x + dx + r * 1.6, y + r), fill=(236, 240, 242))
    d.polygon([(0, GROUND), (260, 700), (620, GROUND)], fill=(140, 150, 138))
    d.polygon([(1250, GROUND), (1640, 660), (W, 790), (W, GROUND)], fill=(128, 141, 130))
    d.rectangle((0, GROUND, W, H), fill=(171, 143, 106))

    floors, left, width, height = 9, 640, 560, 66
    built = progress * floors
    for f in range(math.ceil(built)):
        part = min(1, built - f)
        base = GROUND - f * height
        top = base - height * part
        for c in range(6):
            x = left + c * (width - 18) / 5
            d.rectangle((x, top, x + 18, base), fill=(134, 134, 130))
        if part == 1:
            d.rectangle((left - 14, top - 9, left + width + 14, top + 5), fill=(163, 163, 157))
            if f < built - 3:  # walls follow three floors behind
                for c in range(5):
                    x = left + 18 + c * (width - 18) / 5
                    d.rectangle((x, top + 5, x + 90, base - 9), fill=(196, 118, 82))
                    d.rectangle((x + 28, top + 18, x + 62, base - 20), fill=(74, 98, 112))

    crane = (222, 164, 38)
    d.rectangle((1330, 130, 1354, GROUND), fill=crane)
    reach = math.cos(hour * 2.3 + when.toordinal())
    tip = 1342 - 620 * reach
    d.line((1342 + 190 * reach, 160, tip, 160), fill=crane, width=13)
    d.line((1342, 100, tip, 156), fill=crane, width=4)
    hook = 1342 - 480 * reach
    drop = 300 + 140 * math.sin(hour * 5)
    d.line((hook, 160, hook, drop), fill=(50, 50, 50), width=3)
    d.rectangle((hook - 32, drop, hook + 32, drop + 20), fill=(120, 84, 56))
    if 7 <= hour < 17:
        for _ in range(7):
            x, y = rnd.randint(120, W - 120), rnd.randint(GROUND + 40, H - 60)
            d.rectangle((x, y, x + 13, y + 32), fill=(242, 102, 34))
            d.ellipse((x, y - 13, x + 13, y), fill=(250, 214, 60))
    img = ImageEnhance.Brightness(img).enhance(light * rnd.uniform(0.94, 1.04))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()


def _md5(text):
    return hashlib.md5(text.encode()).hexdigest()


class Handler(BaseHTTPRequestHandler):
    nonce = secrets.token_hex(16)

    def authorized(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Digest "):
            return False
        p = {k: a or b for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|([^,\s]+))', header)}
        ha1, ha2 = _md5(f"{USER}:{REALM}:{PASSWORD}"), _md5(f"{self.command}:{p.get('uri')}")
        expected = _md5(f"{ha1}:{self.nonce}:{p.get('nc')}:{p.get('cnonce')}:{p.get('qop')}:{ha2}")
        return p.get("nonce") == self.nonce and secrets.compare_digest(expected, p.get("response", ""))

    def do_GET(self):
        if self.path != PATH:
            return self.send_error(404)
        if not self.authorized():
            self.send_response(401)
            self.send_header("WWW-Authenticate", f'Digest realm="{REALM}", qop="auth", nonce="{self.nonce}"')
            self.send_header("Content-Length", "0")
            return self.end_headers()
        body = draw(datetime.now(), 0.93)
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def make_demo(cfg, days, camera_id="simulated"):
    """Past days, one photo every 20 minutes from 06:00 to 19:00."""
    now = datetime.now()
    first = (now - timedelta(days=days)).replace(hour=6, minute=0, second=0, microsecond=0)
    total = max(days, 1)
    count = 0
    for day in range(days):
        for step in range(40):
            when = first + timedelta(days=day, minutes=20 * step)
            path = capture.photo_path(cfg.photos_dir, camera_id, when)
            if not path.exists():
                capture.write_atomic(path, draw(when, 0.04 + 0.88 * (day + step / 40) / total))
                count += 1
    print(f"Created {count} demo photos in {cfg.photos_dir / camera_id}")


def main():
    if "--demo" in sys.argv:
        return make_demo(config.load(), int(sys.argv[sys.argv.index("--demo") + 1]))
    print(f"Simulated camera: http://127.0.0.1:8090{PATH}", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", 8090), Handler).serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
