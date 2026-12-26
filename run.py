"""Starts the app.

    python run.py            everything on this computer (camera on the same network)
    python run.py --office   the dashboard, with photos arriving from the site through R2;
                             also builds the videos asked for in the online dashboard

The site device runs "python -m timelapse.site" instead.
"""
import subprocess
import sys
import time

from timelapse import config

PORT = 8000


def main():
    cfg = config.load()
    office = "--office" in sys.argv
    if office and not cfg.r2:
        raise SystemExit('config.json has no "r2" section. See SETUP-4G.md.')
    commands = [["-m", "timelapse.online"]] if office else []
    commands += [["-m", "timelapse.download" if office else "timelapse.capture"],
                 ["-m", "uvicorn", "--factory", "timelapse.api:create_app", "--port", str(PORT),
                  "--log-level", "warning"]]
    if not office and any(c.detection for c in cfg.cameras):
        commands.append(["-m", "timelapse.watch"])
    if not office and any(c.url.startswith("http://127.0.0.1:8090/") for c in cfg.cameras):
        commands.insert(0, ["-m", "timelapse.simcam"])
    running = [subprocess.Popen([sys.executable, *c], cwd=config.ROOT) for c in commands]
    print(f"\nDashboard: http://localhost:{PORT}\nPress Ctrl+C to stop.\n", flush=True)
    try:
        while all(p.poll() is None for p in running):
            time.sleep(1)
        print("One part stopped unexpectedly; see the message above. Stopping the rest.")
    except KeyboardInterrupt:
        pass
    finally:
        for p in running:
            p.terminate()


if __name__ == "__main__":
    main()
