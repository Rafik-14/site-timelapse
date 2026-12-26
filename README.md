# Site timelapse

Takes photos of a construction site on a schedule, lets you review them, and builds timelapse videos.

```
timelapse.capture ──> photos/ ──> FastAPI + FFmpeg ──> React dashboard
```

The camera can be on this computer's network, or on a remote site that sends its photos over 4G through
Cloudflare R2. For the remote site, follow [SETUP-4G.md](SETUP-4G.md). To put
the dashboard online for you and your client, with a login, follow [ONLINE.md](ONLINE.md). To get an alert on
your phone when a person or vehicle enters the site at night, follow [ALERTS.md](ALERTS.md).

The network is modelled in [network/site-network.pkt](network/site-network.pkt) (open it with Cisco Packet
Tracer 8.2.2 or newer). A server stands in for the camera and another for R2.

## Install (once)

Needs Python 3.11+, Node.js and FFmpeg (on the PATH, or set its full path as `ffmpeg` in `config.json`).

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
npm --prefix dashboard install
npm --prefix dashboard run build
```

## Run

```powershell
.venv\Scripts\python run.py
```

Open http://localhost:8000. The first run creates `config.json`, set to a simulated camera.
To fill the library with 10 days of simulated photos:

```powershell
.venv\Scripts\python -m timelapse.simcam --demo 10
```

## Connect a real camera

Add it to `cameras` in `config.json`, then restart:

```json
{
  "id": "camera1",
  "name": "Main site",
  "url": "http://192.168.1.64/ISAPI/Streaming/channels/101/picture",
  "username": "admin",
  "password": "...",
  "interval_minutes": 10,
  "active_hours": [7, 18]
}
```

Some Hikvision models use `channels/1/picture` instead. Test with `python -m timelapse.capture --once`.
`config.json` holds the camera password and is ignored by Git.

## Good to know

- Photos are stored as `photos/<camera>/<YYYY-MM-DD>/<HH-MM-SS>.jpg`. Photos copied there with the same
  naming appear in the dashboard within about 10 seconds.
- Keyboard: Space plays, left and right arrows step through photos, H hides the current one.
- The app never changes or deletes photos. "Hide" only leaves them out of videos.
- `data/` holds the database, thumbnails and videos. If it is lost, the photo list is rebuilt from
  `photos/`, but hidden choices and exported videos are gone.
- There is no login, so the dashboard only answers on this computer.
- The site part (`timelapse/site.py` and what it imports) needs only Python and Pillow. Alerts also
  need numpy, onnxruntime and the AI model.
- To try alerts on this computer: `python -m timelapse.watch --install`, then `"detection": true` on the camera.
- `dashboard/worker/` is the online backend (Cloudflare Workers); it answers the same requests as `timelapse/api.py`.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
