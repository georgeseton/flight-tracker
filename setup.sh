#!/usr/bin/env bash
# Flight board setup for Raspberry Pi OS (64-bit, desktop).
#
# Run on the Pi as your normal user (not root):
#   curl -fsSL https://raw.githubusercontent.com/georgeseton/flight-tracker/main/setup.sh | bash
#
# Safe to run again at any time: it pulls the latest code and restarts the board,
# and never touches config.json (API keys and settings) or credit.json.
set -euo pipefail

REPO="https://github.com/georgeseton/flight-tracker.git"
APP_DIR="$HOME/flight-tracker"
RUN_USER="$(id -un)"
SERVICE=/etc/systemd/system/flightboard.service

step() { printf '\n\033[1;33m==> %s\033[0m\n' "$*"; }

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not with sudo. It asks for your password when it needs it."
  exit 1
fi

step "Installing system packages (a few minutes the first time)"
sudo apt-get update -qq
sudo apt-get install -y -qq git python3-venv python3-pip curl
if ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null; then
  sudo apt-get install -y -qq chromium || sudo apt-get install -y -qq chromium-browser
fi

step "Getting the latest board code"
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only
else
  git clone "$REPO" "$APP_DIR"
fi

step "Installing speech recognition (faster-whisper)"
[ -d "$APP_DIR/.venv" ] || python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q faster-whisper

step "Downloading the speech model now, so the first question isn't slow"
WHISPER_MODEL="$(python3 -c "import json,sys
try: print(json.load(open('$APP_DIR/config.json')).get('whisper_model','base.en'))
except Exception: print('base.en')")"
"$APP_DIR/.venv/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('$WHISPER_MODEL', device='cpu', compute_type='int8')"

step "Creating config.json (keys are added later on the settings page)"
if [ ! -f "$APP_DIR/config.json" ]; then
  echo '{"aerodatabox_key": "", "anthropic_key": ""}' > "$APP_DIR/config.json"
  chmod 600 "$APP_DIR/config.json"
else
  echo "Already there - leaving your settings alone."
fi

step "Starting the board automatically at boot"
sudo tee "$SERVICE" >/dev/null <<EOF
[Unit]
Description=Manchester flight board
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python $APP_DIR/board.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable flightboard >/dev/null
sudo systemctl restart flightboard

step "Opening it full screen when the desktop starts"
cat > "$APP_DIR/kiosk.sh" <<'EOF'
#!/usr/bin/env bash
# Waits for the board to be up, then shows it full screen with the mic allowed.
for _ in $(seq 1 60); do
  curl -fs http://localhost:8080/api/board >/dev/null && break
  sleep 2
done
BROWSER="$(command -v chromium || command -v chromium-browser)"
exec "$BROWSER" --kiosk --noerrdialogs --disable-infobars --no-first-run \
  --password-store=basic --use-fake-ui-for-media-stream \
  --disable-session-crashed-bubble --check-for-update-interval=31536000 \
  http://localhost:8080
EOF
chmod +x "$APP_DIR/kiosk.sh"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/flightboard.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Flight board
Exec=$APP_DIR/kiosk.sh
X-GNOME-Autostart-enabled=true
EOF

step "Keeping the screen on (no blanking)"
if command -v raspi-config >/dev/null; then
  sudo raspi-config nonint do_blanking 1 || true
fi

step "Checking it's running"
for _ in $(seq 1 15); do
  curl -fs http://localhost:8080/api/board >/dev/null && OK=1 && break
  sleep 2
done
if [ "${OK:-}" = 1 ]; then
  IP="$(hostname -I | awk '{print $1}')"
  cat <<EOF

  ✈  Flight board is running.

  Settings (from your phone or laptop on the same Wi-Fi):
      http://$(hostname).local:8080/settings
      http://$IP:8080/settings   (if .local doesn't work)

  Next:
   1. Add the flight data and Claude keys on the settings page, then set the credit.
   2. Rotate the screen to landscape: Preferences > Screen Configuration.
   3. Reboot (sudo reboot) and the board opens full screen by itself.

  To update later, run the same one-line command again.
EOF
else
  echo "The board didn't start. Show Claude the output of:  journalctl -u flightboard -n 50"
  exit 1
fi
