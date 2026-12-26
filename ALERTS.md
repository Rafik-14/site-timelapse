# Alerts for people and vehicles

Outside working hours, the site device looks at the camera about once a second. When a person or vehicle
appears, it saves a photo with a frame around them, sends it to your phone with Telegram, and shows it on
the dashboard's **Alerts** page. Any ordinary IP camera works: the recognition runs on the Raspberry Pi,
with a free model (YOLOX, Apache 2.0 licence).

It runs in three steps: something moved in the zone, the AI says it is a person or vehicle, and it is seen
twice (or once without doubt). The same kind is then not reported again for 5 minutes.

## 1. The Raspberry Pi

Do [SETUP-4G.md](SETUP-4G.md) first. Detection needs the **64-bit** Raspberry Pi OS:

```bash
cd /opt/site-timelapse
sudo apt install python3-pil python3-numpy python3-venv
python3 -m venv --system-site-packages .venv
.venv/bin/pip install onnxruntime
.venv/bin/python -m timelapse.watch --install      # downloads the AI model, 20 MB
```

In `/etc/systemd/system/site-timelapse.service`, change the start line, then reload:

```ini
ExecStart=/opt/site-timelapse/.venv/bin/python -m timelapse.site
```

```bash
sudo systemctl daemon-reload && sudo systemctl restart site-timelapse
```

In `config.json`, add this to the camera:

```json
"detection": true
```

## 2. Your phone

1. In Telegram, write to **@BotFather**, send `/newbot` and follow the questions. It gives you a token.
2. Send any message to your new bot. To alert several people, create a group and add the bot to it instead,
   then write `/start` in the group.
3. In the site's `config.json`, beside `cameras` (not inside it):

   ```json
   "telegram": { "token": "the token", "chat_id": "0" }
   ```

4. Find the chat number, put it in `chat_id`, then test:

   ```bash
   .venv/bin/python -m timelapse.telegram --chats
   .venv/bin/python -m timelapse.telegram --test
   ```

Keep the token private: anyone who has it can use your bot. Without 4G, alerts wait and arrive later, marked "Sent late".

## 3. Hours, days and zone

On the dashboard, open **Alerts**. The administrator chooses the hours (18:00 to 6:00 at first), the days
watched all day (Friday), and draws the zone on a photo. Leave the street out of the zone. **Pause** is for
evenings when people work late. Viewers see the alerts but cannot change anything.

Changes reach the site within 5 minutes, to save 4G data.

## 4. Test it on site, at night

Walk through the zone after dark, near and far, and check your phone. This is the only real proof that the
camera's position and night light are good enough. You can also record a clip and try it:

```bash
.venv/bin/python -m timelapse.watch --test clip.mp4
```

It prints what it found, saves the framed pictures, and shows the time needed per picture. That command needs FFmpeg.

## What to expect

- **It is a help, not a guard.** People who are far away, badly lit, seen from straight above, or hidden can be
  missed. Vehicles seen from above are the weakest point.
- Choose a camera with infrared light that reaches across the zone, and mount it at an angle, not pointing down.
- If someone cuts the power or the 4G, no alert can leave. The Alerts page says so after 20 minutes without news.
- Follow local rules on filming people and tell workers about the camera.

## Problems

The Alerts page shows what is wrong. The most common:

| Message | What to do |
|---|---|
| `The AI model is missing` | Run `python -m timelapse.watch --install`. |
| `A package is missing for detection` | Do step 1 again, and check that the service uses `.venv`. |
| `The camera does not answer` | Check the camera's cable, power and address. |
| `check the bot token` or `check the chat id` | Correct the `telegram` part of `config.json`. |

Recording photos continues whatever happens to detection.
