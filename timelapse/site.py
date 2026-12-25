"""The site device: takes photos and sends them to R2, in one program.

    python -m timelapse.site
"""
import threading

from . import capture, config
from .upload import Uploader


def main():
    cfg = config.load()
    if not cfg.r2:
        raise SystemExit('config.json has no "r2" section. See SETUP-4G.md.')
    threading.Thread(target=Uploader(cfg).run_forever, daemon=True).start()
    capture.main()


if __name__ == "__main__":
    main()
