# Sending photos from the site over 4G

```
SITE                                                   OFFICE
Camera ── switch ── 4G router ~~~> Cloudflare R2 ~~~>  Your PC (run.py --office)
             └── Raspberry Pi (timelapse.site)
```

The site device takes the photos, keeps a copy and sends them. If 4G drops, photos wait on its disk and are
sent when it returns, newest first. Your PC checks R2 every minute and can be off the rest of the time.

## 1. Cloudflare (once)

1. Create a Cloudflare account and open **R2 object storage**. Complete the checkout to turn R2 on. Storage
   up to 10 GB a month is free; above that you are billed for what you use.
2. Create a bucket named `site-timelapse`. Leave the jurisdiction on its default, and keep the bucket private.
3. On the R2 overview page, under **Account Details**, choose **Manage** next to **API Tokens**. Create two
   tokens, both limited to this bucket:

   | Token | Permission | Used by |
   |---|---|---|
   | `site` | Object Read & Write | The site device |
   | `office` | Object Read & Write | Your PC (it sends finished videos to the online dashboard) |

4. Note each token's **Access Key ID** and **Secret Access Key** (the secret is shown once), and your
   **Account ID**. If the site device is stolen, delete the `site` token and create a new one.

## 2. Your PC

In `config.json`, use the layout of `config.office.example.json` with the `office` token. The camera `id`
must be the same on both sides. No camera password is needed here. Then:

```powershell
.venv\Scripts\python run.py --office
```

To open the dashboard from any phone or computer, and share it with your client, continue with
[ONLINE.md](ONLINE.md).

## 3. The site device (Raspberry Pi)

It needs Python 3.10 or newer and Pillow, which makes the thumbnails:

```bash
sudo apt install python3-pil
```

Copy the `timelapse` folder to `/opt/site-timelapse`, and
`config.site.example.json` as `/opt/site-timelapse/config.json`. Fill in the camera and the `site` token.

Test it:

```bash
cd /opt/site-timelapse
chmod 600 config.json
python3 -m timelapse.capture --once   # should print "saved"
python3 -m timelapse.site             # should print "1 sent" after a few seconds, then Ctrl+C
```

To start it at every boot, create `/etc/systemd/system/site-timelapse.service`, replacing `pi` with your user:

```ini
[Unit]
Description=Site timelapse
After=network.target

[Service]
User=pi
WorkingDirectory=/opt/site-timelapse
ExecStart=/usr/bin/python3 -m timelapse.site
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now site-timelapse
journalctl -u site-timelapse -f       # follow what it does
```

For alerts when a person or vehicle enters at night, continue with [ALERTS.md](ALERTS.md).

**Set the time zone** with `sudo timedatectl set-timezone Africa/Algiers`: photo names use local time.

**Clock:** most Raspberry Pi models have no clock battery. After a power cut without 4G, the time can be wrong
until the signal returns, and photos get the wrong time. A small clock module (DS3231), or a Pi 5 with its
battery, avoids this.

## 4. Data use

The camera decides the size of each photo. Check a saved photo, then: size x photos per day x 30.
At 0.5 MB and 66 photos a day (every 10 minutes, 7:00 to 18:00), that is about 1 GB a month. If photos are
larger, lower the resolution or picture quality in the camera's settings. Alerts add a little: a photo of
about 0.1 to 0.2 MB each time, sent twice (Telegram and dashboard), and small checks every 5 minutes.

## Problems

| Message | What to do |
|---|---|
| `R2 cannot be reached` | No internet. Photos are kept and sent later. |
| `check the R2 keys` | Wrong key, wrong bucket for this token, or a read-only token on site. |
| `the clock on this device is wrong` | Set the date and time. |
| `HTTP Error 401` from the camera | Wrong camera user or password. |
| `HTTP Error 404` from the camera | Try `channels/1/picture` instead of `channels/101/picture`. |
