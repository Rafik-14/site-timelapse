"""Sends each alert to a Telegram chat, straight from the site device. Standard library only.

    python -m timelapse.telegram --chats   show the chats that wrote to your bot, with their ids
    python -m timelapse.telegram --test    send a test message
"""
import json
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

from . import alerts, config

CHECK_SECONDS = 2
RETRY_SECONDS = 20
TOO_OLD_SECONDS = 24 * 3600
API = "https://api.telegram.org"


class TelegramError(Exception):
    def __init__(self, message, permanent=False):
        super().__init__(message)
        self.permanent = permanent  # this message can never be sent


def call(token, method, fields=None, photo=None, api=API):
    edge = secrets.token_hex(16)
    body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                    for k, v in (fields or {}).items())
    if photo:
        body += (f'--{edge}\r\nContent-Disposition: form-data; name="photo"; filename="alert.jpg"\r\n'
                 "Content-Type: image/jpeg\r\n\r\n").encode() + photo + b"\r\n"
    body += f"--{edge}--\r\n".encode()
    request = urllib.request.Request(f"{api}/bot{token}/{method}", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={edge}"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())["result"]
    except urllib.error.HTTPError as e:
        try:
            reason = json.loads(e.read())["description"]
        except (ValueError, KeyError):
            reason = e.reason
        hint = {401: " (check the bot token)", 404: " (check the bot token)", 403: " (the chat must write to the bot first)"}.get(e.code, "")
        if e.code == 400 and "chat" in reason.lower():
            hint = " (check the chat id)"
        raise TelegramError(f"Telegram answered {e.code}: {reason}{hint}", permanent=e.code == 400 and not hint) from None
    except (OSError, ValueError) as e:  # the address contains the token, so never print it
        raise TelegramError(f"Telegram cannot be reached: {type(getattr(e, 'reason', e)).__name__}") from None


class Sender:
    def __init__(self, cfg, api=API):
        self.cfg, self.api = cfg, api

    def ledger(self, camera_id):
        return alerts.folder(self.cfg, camera_id) / "telegram.txt"

    def run_once(self):
        """Oldest first. Raises TelegramError when the connection fails; the alert is kept."""
        count = 0
        for cam in self.cfg.cameras:
            ledger = self.ledger(cam.id)
            sent = set(ledger.read_text().split()) if ledger.exists() else set()
            for path in sorted(alerts.folder(self.cfg, cam.id).glob("*.jpg")):
                alert = alerts.describe(path.stem)
                if not alert or path.stem in sent:
                    continue
                at = datetime.fromisoformat(alert["at"])
                if (datetime.now() - at).total_seconds() > TOO_OLD_SECONDS:
                    self._done(ledger, path.stem)  # for example alerts from before Telegram was set up
                    continue
                late = "" if (datetime.now() - at).total_seconds() < 300 else "\nSent late: the site had no connection."
                try:
                    call(self.cfg.telegram.token, "sendPhoto", {
                        "chat_id": self.cfg.telegram.chat_id,
                        "caption": f"\u26a0\ufe0f {alerts.sentence(alert)}\n{cam.name}, {at:%d/%m/%Y %H:%M}{late}",
                    }, path.read_bytes(), self.api)
                    count += 1
                except TelegramError as e:
                    if not e.permanent:
                        raise
                    print(f"[telegram] skipped {path.stem}: {e}", flush=True)
                self._done(ledger, path.stem)
        return count

    @staticmethod
    def _done(ledger, name):
        with open(ledger, "a", encoding="ascii") as f:
            f.write(name + "\n")

    def write_status(self, error):
        for cam in self.cfg.cameras:
            path = alerts.folder(self.cfg, cam.id) / "telegram.json"
            if alerts.read_json(path, {}).get("error", "") != error:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"error": error}))

    def run_forever(self):
        last_error = None
        while True:
            error = None
            try:
                self.run_once()
            except Exception as e:
                error = str(e) if isinstance(e, TelegramError) else type(e).__name__
                if error != last_error:
                    print(f"[telegram] {error}. Alerts are kept and sent later.", flush=True)
            last_error = error
            try:
                self.write_status(error)
            except OSError:
                pass
            time.sleep(RETRY_SECONDS if error else CHECK_SECONDS)


def start(cfg):
    if cfg.telegram:
        threading.Thread(target=Sender(cfg).run_forever, daemon=True).start()


def main():
    cfg = config.load()
    if not cfg.telegram:
        raise SystemExit('config.json has no "telegram" section. See ALERTS.md.')
    try:
        if "--chats" in sys.argv:
            chats = {}
            for update in call(cfg.telegram.token, "getUpdates"):
                chat = next((v["chat"] for v in update.values() if isinstance(v, dict) and "chat" in v), None)
                if chat:
                    chats[chat["id"]] = chat.get("title") or chat.get("first_name") or "?"
            for chat_id, name in chats.items():
                print(f"{chat_id}  {name}")
            if not chats:
                print("No chats yet. Write a message to your bot (or in the group it joined), then try again.")
        else:
            call(cfg.telegram.token, "sendMessage", {"chat_id": cfg.telegram.chat_id, "text": "Test: site alerts will arrive here."})
            print("Sent. Check your phone.")
    except TelegramError as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
