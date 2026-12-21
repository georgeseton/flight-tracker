#!/usr/bin/env bash
# Shows the board full screen, as either the browser or the Qt app depending on
# the "Screen app" setting. Switches over within a few seconds if the setting changes.
# Closing it normally (Alt+F4 or Ctrl+Q) leaves you at the desktop until next boot.
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
for _ in $(seq 1 60); do
  curl -fs http://localhost:8080/api/board >/dev/null && break
  sleep 2
done

wanted() {
  "$APP_DIR/.venv/bin/python" -c "import json
try: print(json.load(open('$APP_DIR/config.json')).get('display_app', 'web'))
except Exception: print('web')"
}

launch() {
  if [ "$1" = qt ]; then
    QT_QPA_PLATFORM="wayland;xcb" exec "$APP_DIR/.venv/bin/python" "$APP_DIR/qt/board_app.py" --fullscreen
  else
    BROWSER="$(command -v chromium || command -v chromium-browser)"
    exec "$BROWSER" --kiosk --noerrdialogs --disable-infobars --no-first-run \
      --password-store=basic --use-fake-ui-for-media-stream \
      --disable-session-crashed-bubble --check-for-update-interval=31536000 \
      http://localhost:8080
  fi
}

current="$(wanted)"
launch "$current" &
pid=$!
while true; do
  sleep 5
  if ! kill -0 "$pid" 2>/dev/null; then
    wait "$pid"; rc=$?
    [ "$rc" -eq 0 ] && exit 0          # closed on purpose
    current="$(wanted)"                # crashed: start it again
    launch "$current" & pid=$!
    continue
  fi
  now="$(wanted)"
  if [ "$now" != "$current" ]; then    # setting changed: swap apps
    kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
    current="$now"
    launch "$current" & pid=$!
  fi
done
