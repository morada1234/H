# Exchanges the one-time code for a refresh token and sends it privately to Telegram
import json, os, re, requests
# read from the event file so the pasted URL is never printed in the public log
code = json.load(open(os.environ["GITHUB_EVENT_PATH"]))["inputs"]["url"].strip()
m = re.search(r"code=([^&\s]+)", code)
code = requests.utils.unquote(m.group(1) if m else code)
r = requests.post("https://oauth2.googleapis.com/token", timeout=60, data={"code": code, "client_id": os.environ["YT_CLIENT_ID"],
    "client_secret": os.environ["YT_CLIENT_SECRET"], "redirect_uri": "http://localhost", "grant_type": "authorization_code"})
if not r.ok or "refresh_token" not in r.json():
    raise SystemExit(f"Failed: {r.json().get('error', 'no refresh_token')}. Get a new code and retry.")
t = requests.post(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage", timeout=60,
    data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": "YT_REFRESH_TOKEN:\n" + r.json()["refresh_token"]})
if not t.ok: raise SystemExit("Telegram send failed")
print("Sent to Telegram")
