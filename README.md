# GrowPlay

A parent-curated, per-device learning video portal. A FastAPI server picks
YouTube lessons for each device by theme, has Claude score and translate them,
and serves a mobile-first web player. Full specification: [`project-v17.md`](project-v17.md).

## What is here

- `app.py`: FastAPI server with the HTTP API from spec section 8 (themes, device
  assignment, blocklist, check-video, search, tune, captions and AI summary,
  moderated comments, watch history, daily Shorts cap, screen-time and bedtime
  lock, Cast queue, `/tv` receiver, APK version check).
- `skills/growplay-curator/SKILL.md`: the Claude curator rules for the four modes
  `gate_search`, `score_videos`, `translate_and_summarize` and `moderate_comments`.
- `static/index.html`: the shared web player UI (also used as the APK `WebView` page).
- `static/tv.html`: the TV / Cast receiver page.
- `tests/test_growplay.py`: offline tests. YouTube, Claude and transcript calls are faked.

## Run

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill in the keys and PARENT_PIN
export $(grep -v '^#' .env | xargs)
uvicorn app:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips=127.0.0.1
```

Open `http://127.0.0.1:8000/?device=kid-a`. Put the server behind an HTTPS reverse
proxy for real use. Five quick taps on the GrowPlay logo open the parent panel.

## Test

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Safety rules enforced by the server

- Every write and every parent read requires `X-Parent-Pin`. The comparison is
  constant-time, and 5 failures in 15 minutes locks out the client IP.
- Videos are shown only if they were approved for that device's themes and their
  channel is not blocked. Claude may only pick IDs it was given, and scores are
  clamped and validated before anything is saved.
- Short-eligibility comes from the video duration, not from the model.
- Search goes through a Claude gate first. Off-topic queries never reach YouTube.
  Each device gets 10 live search calls per day.

## Deploy on a server

The PIN lockout counts failures per client IP. Run uvicorn with
`--proxy-headers --forwarded-allow-ips=127.0.0.1` so that behind the reverse proxy
the real client address is used. Without it, every request looks like it comes from
127.0.0.1, and a few wrong PINs from anyone would lock the parent out for everyone.
Only the local proxy is trusted, so clients cannot forge the header.


Assumes Ubuntu/Debian, the code in `/opt/growplay`, and a reverse proxy
(Caddy, Nginx + Let's Encrypt, or Cloudflare Tunnel) that forwards HTTPS to
`127.0.0.1:8000`. Keep `usesCleartextTraffic="false"` in the APK; the server
must be HTTPS.

```bash
sudo mkdir -p /opt/growplay && sudo cp -r . /opt/growplay && cd /opt/growplay
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
sudo apt-get install -y sqlite3
cp .env.example .env && chmod 600 .env   # fill in keys and a strong PARENT_PIN
```

`/etc/systemd/system/growplay.service`:

```ini
[Unit]
Description=GrowPlay FastAPI Server
After=network.target

[Service]
WorkingDirectory=/opt/growplay
EnvironmentFile=/opt/growplay/.env
ExecStart=/opt/growplay/.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips=127.0.0.1
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now growplay
```

Scheduled jobs (`crontab -e`, as the service user):

```cron
# Nightly online backup, keeps 14 days (scripts/backup.sh checks integrity first)
30 2 * * * GROWPLAY_DB=/opt/growplay/growplay.db GROWPLAY_BACKUP_DIR=/opt/growplay/backups /opt/growplay/scripts/backup.sh > /dev/null
# Daily feed refresh (uses the same curation cache, so repeat runs are cheap)
0 6 * * * curl -sf -X POST http://127.0.0.1:8000/api/tune -H "Content-Type: application/json" -H "X-Parent-Pin: change_this_pin" -d '{"mode":"append","child_age":8}' > /dev/null
```

Give each phone its own settings (run once per device, from your machine):

```bash
curl -X PUT https://yourdomain.com/api/devices/kid-a/themes -H "Content-Type: application/json" \
  -H "X-Parent-Pin: change_this_pin" \
  -d '{"label":"Phone A","theme_ids":["growth-mindset"],"child_age":7,"target_lang":"ta","timezone":"Asia/Kolkata","daily_shorts_limit":4,"daily_minutes_limit":45,"bedtime_start":"20:30","bedtime_end":"07:00"}'
```

## Android app (`growplay-android/`)

- GitHub Actions builds the signed release APK in the cloud. Open **Actions →
  Build signed GrowPlay APK → Run workflow**, choose `main`, and optionally
  provide `server_host`. A push to `main` touching `growplay-android/**` also
  builds it. The workflow copies the release APK to
  `growplay-android/releases/app-release.apk` and commits it back to `main`.
- Repository **Variables**: add `SERVER_HOST` with your live HTTPS host only,
  for example `growplay.example.com` (do not include `https://`). The workflow
  uses the manual `server_host` input first, then `vars.SERVER_HOST`. If neither
  is set, the build stops instead of using a stale host.
- Repository **Secrets**: add `KEYSTORE_BASE64` with the base64 encoding of your
  backed-up `.jks` file, and `KEYSTORE_PASS` with that keystore's store password.
  The workflow decodes the keystore to `growplay-android/release.jks` and reuses
  it, so future APK updates keep the same signing identity. The expected key
  alias is `growplay`; if your backed-up keystore uses another alias, also add
  the optional `KEY_ALIAS` secret. If the key password differs from the store
  password, also add the optional `KEY_PASSWORD` secret.
- Keep the `.jks` backed up off GitHub and keep `KEYSTORE_PASS` private. Every
  future build must use the same signing key, or the update will not install over
  the existing app and the device's stored settings may be lost.
- Device setup (about 30 seconds): open GrowPlay, tap the logo five times, unlock
  with fingerprint or screen lock, tap **Manage Official YouTube**, then **Disable**.
  Set the GrowPlay icon in the same home-screen slot and enable App pinning.
  Under Android 12+, enable "Open by default" for `youtube.com` and `youtu.be`
  so shared links open GrowPlay.

## Parent panel (`/parent`)

One page controls every device, on the web and in the Android app. Open it at
`/parent` (or use "Open full dashboard" in the player's parent sheet) and enter the
parent PIN. From there a parent can:

- add or remove screen time and Shorts for today, lock or unlock a device now, and reset today;
- edit each device's name, age, language, time zone, daily limits, bedtime and themes;
- add, enable, disable or delete themes and their tags, and find new lessons;
- remove lessons, block or unblock channels, and clear watch history and the TV queue.

The page uses one PIN-gated call, `GET /api/parent/dashboard?device=`, plus the
per-device endpoints `POST /api/devices/{id}/today`, `POST /api/devices/{id}/reset-today`,
`DELETE /api/videos/{id}`, `DELETE /api/history/{id}` and `DELETE /api/cast/{id}`.
On Android, the biometric prompt unlocks the page with the PIN saved in encrypted storage.

## Network lockdown (router / Pi-hole / DNS)

- Block `youtube.com`, `m.youtube.com`, `youtu.be`, `youtubei.googleapis.com`
  and `youtube.googleapis.com` on the child's profile.
- Keep `youtube-nocookie.com`, `googlevideo.com` and `ytimg.com` open for playback.
- Do not block `google.com`, `googleapis.com` or `gstatic.com`.

## Not included / known gaps

- The Android project has not been compiled in this sandbox: there is no
  Android SDK here. Build it once in Android Studio before you rely on it.
- The launcher icon is a placeholder (`mipmap-xxxhdpi/ic_launcher.png` plus an
  adaptive vector icon). Replace it with your final artwork.
- `scripts/backup.sh` could not be run end to end here (no `sqlite3` CLI).
- WebAuthn passkeys and the "Open by default" settings checks are not automated.
- Block / manage actions still ask for the PIN in the web panel. The native
  biometric prompt only opens the panel.

- `GET /api/devices/{id}` and `GET /api/cast` are open without the PIN. Any caller can
  create a device row by asking for a new id, and read a device's settings or TV queue.
- The daily tune cron line passes the PIN on the command line, so it is visible to other
  users on the host through the process list. Prefer a root-only crontab or a script that reads
  the PIN from `.env`.
- The Android app is not compiled in the sandbox. Build it in Android Studio before release.
