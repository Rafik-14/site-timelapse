"""Watches the cameras outside working hours and saves an alert when a person or vehicle appears.

    python -m timelapse.watch                    keep watching (the site device starts this itself)
    python -m timelapse.watch --install          download the AI model, once (20 MB)
    python -m timelapse.watch --test video.mp4   try it on a video or picture; saves the result beside it
"""
import hashlib
import io
import json
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from . import alerts, config
from .capture import fetch, write_atomic

MODEL = config.ROOT / "models" / "yolox_tiny.onnx"
MODEL_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_tiny.onnx"
MODEL_SHA256 = "427cc366d34e27ff7a03e2899b5e3671425c262ea2291f88bb942bc1cc70b0f7"
LOOK_SECONDS = 1
QUIET_SECONDS = 5 * 60   # after an alert, the same kind is not reported again for this long
STATUS_SECONDS = 5 * 60
FAILURES = 10            # pictures missed in a row before it counts as a problem


def install():
    if MODEL.exists() and hashlib.sha256(MODEL.read_bytes()).hexdigest() == MODEL_SHA256:
        return print("The model is already installed.")
    print("Downloading the AI model (20 MB)...", flush=True)
    with urllib.request.urlopen(MODEL_URL, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise SystemExit("The downloaded file is not the expected model. Try again.")
    write_atomic(MODEL, data)
    print("Installed.")


def load_model():
    if not MODEL.exists():
        raise RuntimeError("The AI model is missing. Run: python -m timelapse.watch --install")
    try:
        from .vision import Model
        return Model(MODEL)
    except ImportError as e:
        raise RuntimeError(f"A package is missing for detection: {e.name}") from None


def marked(img, found, width=1280):
    """The picture with a frame around each object, as JPEG bytes."""
    from PIL import Image, ImageDraw
    img = img.copy()
    d = ImageDraw.Draw(img)
    line = max(2, img.width // 400)
    for _, _, (a, b, c, e) in found:
        d.rectangle((a - line, b - line, c + line, e + line), outline=(255, 45, 140), width=line)
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=80)
    return out.getvalue()


class Watcher:
    def __init__(self, cfg, cam, model, get=fetch):
        self.cfg, self.cam, self.model, self.get = cfg, cam, model, get
        self.folder = alerts.folder(cfg, cam.id)
        self.scene, self.failures, self.problem = None, 0, None
        self.reported = {}        # kind -> when
        self.written = (None, 0)  # last status and when

    def write_status(self, state, error=None):
        """Also a sign of life: the dashboard warns when it gets old."""
        now = time.time()
        if (state, error) != self.written[0] or now - self.written[1] >= STATUS_SECONDS or now < self.written[1]:
            data = {"checked_at": int(now), "state": state, "error": error}
            write_atomic(self.folder / "status.json", json.dumps(data).encode())
            self.written = ((state, error), now)

    def save(self, img, found, now):
        best = {}
        for kind, score, _ in found:
            best[kind] = max(best.get(kind, 0), round(score * 100))
        name = f"{now:%Y%m%d%H%M%S}" + "".join(f"_{k}-{best[k]}" for k in sorted(best))
        write_atomic(self.folder / f"{name}.jpg", marked(img, found))
        print(f"[watch] {self.cam.id}: {alerts.sentence(alerts.describe(name))}", flush=True)
        return name

    def step(self, now=None):
        """One look. Returns the name of a new alert, or None."""
        from PIL import Image

        from .vision import Scene
        now = now or datetime.now()
        s = alerts.settings(self.cfg, self.cam.id)
        state = alerts.state(s, now)
        if state != "watching":
            self.scene, self.failures, self.problem = None, 0, None
            self.write_status(state)
            return None
        if self.scene is None or self.scene.zone != tuple(s["zone"]):
            self.scene = Scene(self.model, s["zone"])
        try:
            img = Image.open(io.BytesIO(self.get(self.cam, timeout=5))).convert("RGB")
        except Exception as e:
            self.failures += 1
            if self.failures >= FAILURES:
                self.problem = f"The camera does not answer: {type(e).__name__}: {e}"
            self.write_status("watching", self.problem)
            return None
        self.failures, self.problem = 0, None
        self.write_status("watching")
        found = self.scene.confirmed(img)
        at = now.timestamp()
        if not any(at - self.reported.get(kind, 0) >= QUIET_SECONDS for kind, _, _ in found):
            return None
        for kind, _, _ in found:
            self.reported[kind] = at
        return self.save(img, found, now)

    def run_forever(self):
        while True:
            began = time.monotonic()
            pause = LOOK_SECONDS
            try:
                self.step()
                if self.scene is None:
                    pause = 5  # outside the hours: only check the settings
            except Exception as e:  # keep watching whatever happens
                print(f"[watch] {self.cam.id}: {type(e).__name__}: {e}", flush=True)
                try:
                    self.write_status("failed", f"{type(e).__name__}: {e}")
                except OSError:
                    pass
                pause = 30
            time.sleep(max(0.1, pause - (time.monotonic() - began)))


def start(cfg):
    """Start watching every camera that has "detection": true. Never stops the timelapse."""
    cameras = [c for c in cfg.cameras if c.detection]
    if not cameras:
        return False
    try:
        model = load_model()
    except Exception as e:
        print(f"[watch] {e}", flush=True)
        for cam in cameras:
            Watcher(cfg, cam, None).write_status("failed", str(e))
        return False
    for cam in cameras:
        print(f"[watch] {cam.id}: ready", flush=True)
        threading.Thread(target=Watcher(cfg, cam, model).run_forever, daemon=True).start()
    return True


def test(source, ffmpeg):
    """Runs the same steps on a file, one picture a second."""
    from PIL import Image

    from .vision import Scene
    model, scene = load_model(), None
    if source.suffix.lower() in (".jpg", ".jpeg", ".png"):
        img = Image.open(source).convert("RGB")
        found = model.find(img, 0.45)
        print("Found: " + (", ".join(f"{k} {s:.0%}" for k, s, _ in found) or "nothing"))
        return source.with_name(source.stem + "_result.jpg").write_bytes(marked(img, found))
    scene = Scene(model)
    process = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", str(source), "-vf", "fps=1", "-f", "image2pipe",
                                "-c:v", "bmp", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    second, spent, seen = 0, 0.0, 0
    while len(header := process.stdout.read(6)) == 6:
        img = Image.open(io.BytesIO(header + process.stdout.read(int.from_bytes(header[2:6], "little") - 6))).convert("RGB")
        began = time.perf_counter()
        found = scene.confirmed(img)
        spent += time.perf_counter() - began
        if found:
            seen += 1
            print(f"{second // 60}:{second % 60:02}  " + ", ".join(f"{k} {s:.0%}" for k, s, _ in found))
            source.with_name(f"{source.stem}_{second:04}.jpg").write_bytes(marked(img, found))
        second += 1
    if process.wait() or not second:
        raise SystemExit("The video could not be read.")
    print(f"{seen} of {second} pictures with a confirmed person or vehicle. {1000 * spent / second:.0f} ms per picture on this device.")


def main():
    if "--install" in sys.argv:
        return install()
    cfg = config.load()
    if "--test" in sys.argv:
        return test(Path(sys.argv[sys.argv.index("--test") + 1]), cfg.ffmpeg)
    from . import telegram
    telegram.start(cfg)
    start(cfg)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
