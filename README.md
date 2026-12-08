# Manchester Airport desk board

A full-screen arrivals and departures board for a Raspberry Pi with a 7" screen.
It flips between arrivals and departures every 15 seconds (tap the screen to flip),
shows the clock, live Manchester weather from the METAR report, the runway in use
(estimated from the wind), and a rare-visitor banner for aircraft like the A380 or 747.

The board itself needs nothing installed, just Python 3.9 or newer.
Voice questions need one extra package (see section 4).

## 1. Try it on your laptop (demo data)

    cd man-board
    python3 board.py

Open http://localhost:8080. With no API key it shows realistic demo flights,
marked "DEMO DATA" in the corner. Weather is always live.

## 2. Switch to real flights

1. Sign up at rapidapi.com, find **AeroDataBox** and subscribe to the free Basic plan.
2. Copy `config.example.json` to `config.json` and paste in your key.
3. Restart `board.py`.

Flights refresh every 5 minutes (`flights_refresh_seconds`). Check your plan's
monthly allowance and raise this if you're getting close to it.
If the API fails, the board keeps showing the last good data.

## 3. On the Raspberry Pi

Copy the folder to `/home/pi/man-board`, then:

**Start the server at boot.** Create `/etc/systemd/system/man-board.service`:

    [Unit]
    Description=Manchester desk board
    After=network-online.target

    [Service]
    ExecStart=/usr/bin/python3 /home/pi/man-board/board.py
    Restart=always
    User=pi

    [Install]
    WantedBy=multi-user.target

Then run `sudo systemctl enable --now man-board`.

**Open it full screen at login.** Add this line to `~/.config/labwc/autostart`:

    chromium --kiosk --noerrdialogs --disable-infobars http://localhost:8080 &

(On older Raspberry Pi OS the command is `chromium-browser`.)

**Rotate the screen.** The Touch Display 2 is portrait by default. Set it to landscape
in Preferences → Screen Configuration.

## 4. Voice questions and the credit counter

Tap **ASK**, speak your question, then tap again or wait 8 seconds. The Pi turns your speech
into text itself, Claude answers using the board's flight and weather data (plus web search
for anything else), and the answer appears in big text and is read aloud.

1. **Hardware:** a USB microphone. A USB speakerphone (mic and speaker in one) is
   easiest, because the Pi 5 has no headphone socket.
2. **Install speech-to-text on the Pi** (the one extra install):

       pip install faster-whisper --break-system-packages

   The first question after boot takes a little longer while the model loads.
3. **API key:** create one at console.anthropic.com, add some credit, set a monthly
   spend limit, and put the key in `config.json` as `anthropic_key`.
4. **Tell the board how much credit you added:**

       python3 board.py --set-credit 10

   The footer then counts down ("AI credit $9.98") using the token usage of each answer,
   and turns orange below $1. Run the same command again whenever you top up.
   It's an estimate. The Console has the true figure.
5. **Let Chromium use the mic without asking:** add `--use-fake-ui-for-media-stream`
   to the kiosk command in step 3.

Using Haiku 5.5, a typical flight question costs about $0.0004, so around 2,500 questions
per dollar. Web searches cost extra, so a general-knowledge question costs a bit more.
With no microphone (e.g. testing on a laptop), ASK opens a box you can type into instead.

## 5. Settings page (for your dad)

Open **http://flightboard.local:8080/settings** from any phone or laptop on the same Wi-Fi.
(Set the Pi's hostname to `flightboard` in Raspberry Pi Imager, or use the Pi's IP address.)
On your own computer it's http://localhost:8080/settings.

From there he can change the rare aircraft list, rows per page, page timing, read-aloud,
speech model, web search, the AI credit balance, the API keys, and how often flights refresh,
and he can restart the board. Changes apply straight away and are saved to `config.json`.
API keys only ever show their last 4 characters.

## Tweaks

- `rows`: how many flights show per page.
- `rare_types`: any aircraft model containing one of these words is starred and
  gets the banner.
- `page_seconds`: how long each page shows before flipping.
- Everything above can also be changed on the settings page.
