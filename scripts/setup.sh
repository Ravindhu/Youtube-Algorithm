#!/usr/bin/env bash
# One-command server bootstrap for GrowPlay.
# Checks prerequisites, creates .venv, installs requirements, creates .env if
# missing, initializes the database, and prints the next steps.
# Safe to run more than once.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

die() { echo "ERROR: $*" >&2; exit 1; }
step() { echo; echo "==> $*"; }

step "Checking prerequisites"
command -v python3 >/dev/null 2>&1 || die "python3 is required. Install Python 3.10+ and retry."
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || die "Python 3.10+ is required (found $(python3 -V 2>&1))."
command -v sqlite3 >/dev/null 2>&1 || die "sqlite3 is required. Try: sudo apt-get install -y sqlite3"
echo "python3 $(python3 -V 2>&1 | cut -d' ' -f2), sqlite3 $(sqlite3 --version | cut -d' ' -f1)"

step "Creating virtual environment (.venv)"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "Dependencies installed."

step "Preparing .env"
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo "Created .env from .env.example (permissions 600)."
else
  echo ".env already exists; leaving it unchanged."
fi

# Load .env into this shell for the database step.
set -a
# shellcheck disable=SC1091
. ./.env
set +a

step "Initializing database"
.venv/bin/python -c "import app; app.init_db(); print('Database ready at', app.DB_PATH)"

placeholders=0
for key in ANTHROPIC_API_KEY YOUTUBE_API_KEY PARENT_PIN; do
  value="${!key:-}"
  if [ -z "$value" ] || [[ "$value" == your_* ]] || [[ "$value" == change_this_pin ]]; then
    echo "WARNING: $key in .env still has a placeholder or is empty."
    placeholders=1
  fi
done

cat <<EOM

==> Setup complete. Next steps

1. Edit .env and set real values for:
     ANTHROPIC_API_KEY, YOUTUBE_API_KEY, PARENT_PIN (use a strong PIN)
$([ "$placeholders" -eq 1 ] && echo "   (placeholders detected; fix them before starting the server)")

2. Start the server (local test):
     cd "$ROOT"
     set -a; . ./.env; set +a
     .venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
   Then open http://127.0.0.1:8000/?device=kid-a in a browser.

3. For real phones, serve it over HTTPS behind a reverse proxy
   (Caddy, Nginx + Let's Encrypt, or Cloudflare Tunnel) and see the
   README section "Deploy on a server" for the systemd unit and cron jobs.

4. Point the Android app at your server. The host is set in:
     growplay-android/app/build.gradle  ->  buildConfigField 'String', 'SERVER_HOST'
   (It is a BuildConfig field, not a line in MainActivity.kt.) Also update the
   <data android:host> entries in app/src/main/AndroidManifest.xml if you change
   the YouTube hosts. Then build in Android Studio.

5. Run the tests any time:  .venv/bin/python -m pytest -q
EOM
