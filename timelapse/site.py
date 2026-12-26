"""The site device: takes photos, watches for people and vehicles, and sends everything, in one program.

    python -m timelapse.site
"""
import threading

from . import capture, config, telegram, watch
from .upload import Uploader


def main():
    cfg = config.load()
    if not cfg.r2:
        raise SystemExit('config.json has no "r2" section. See SETUP-4G.md.')
    threading.Thread(target=Uploader(cfg).run_forever, daemon=True).start()
    telegram.start(cfg)
    threading.Thread(target=watch.start, args=(cfg,), daemon=True).start()
    capture.main()


if __name__ == "__main__":
    main()
