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

The free plan gives 400 units a month and each call costs 2, so the board splits the job:

- **Timetable, delays and cancellations** come from AeroDataBox six times a day
  (`flight_fetch_times`), about 372 units a month. Each call covers the next 11 hours and is
  stored in `flights.json`, so restarting the board doesn't use any more. It counts every call
  and stops before the limit (`monthly_units`).
- **Approaching, landed, taxiing and departed** come from [adsb.fi](https://adsb.fi) every
  minute, with [adsb.lol](https://adsb.lol) as a backup. Both are free with no key, for personal,
  non-commercial use. Aircraft are matched to flights using the open
  [VRS route data](https://github.com/vradarserver/standing-data).

- **Fresher delays, departures, gates and baggage belts** come from
  [MyAirports](https://myairports.online/developers) if you add its free key on the settings page.
  It is checked about every 50 minutes from 05:00 to midnight, using up to 96 of the free plan's
  100 calls a day. If it stops working the board carries on without it.

Without MyAirports, a new delay or cancellation can take up to 3.5 hours to show in the day
(8 overnight).
The plane shown is the planned type until the aircraft itself is seen, then the actual one.
**DUE 17:00** means a flight should have happened by now but hasn't been seen; it is removed after
30 minutes. When three or more are in that state the board fetches the timetable early, up to 8
times in 31 days.
If the API fails, the board keeps showing the last good data.

## 3. On the Raspberry Pi

1. Flash **Raspberry Pi OS (64-bit)** with Raspberry Pi Imager. In its settings, set the hostname
   to `flightboard`, your username and password, Wi-Fi, and turn on SSH.
2. Boot the Pi, then from your Mac: `ssh yourname@flightboard.local`
3. Paste this one line:

       curl -fsSL https://raw.githubusercontent.com/georgeseton/flight-tracker/main/setup.sh | bash

   It installs everything (including speech recognition), starts the board at boot and
   opens it full screen on the display. Running it again later updates to the latest code
   without touching your settings or keys.
4. Rotate the screen to landscape in Preferences → Screen Configuration, then `sudo reboot`.

If anything goes wrong: `journalctl -u flightboard -n 50` shows the board's log.

## 4. Voice questions and the credit counter

Tap **ASK**, speak your question, then tap again or wait 8 seconds. The Pi turns your speech
into text itself, Claude answers using the board's flight and weather data (plus web search
for anything else), and the answer appears in big text and is read aloud.

1. **Hardware:** a USB microphone. A USB speakerphone (mic and speaker in one) is
   easiest, because the Pi 5 has no headphone socket.
2. **Speech-to-text** is installed by `setup.sh`. The first question after boot takes a
   little longer while the model loads.
3. **API key:** create one at console.anthropic.com, add some credit, set a monthly
   spend limit, and put the key in `config.json` as `anthropic_key`.
4. **Tell the board how much credit you added:**

       python3 board.py --set-credit 10

   The footer then counts down ("AI credit $9.98") using the token usage of each answer,
   and turns orange below $1. Run the same command again whenever you top up.
   It's an estimate. The Console has the true figure.

Using Haiku 5.5, a typical flight question costs about $0.0004, so around 2,500 questions
per dollar. Web searches cost extra, so a general-knowledge question costs a bit more.
With no microphone (e.g. testing on a laptop), ASK opens a box you can type into instead.

## 5. Settings page (for your dad)

Open **http://flightboard.local:8080/settings** from any phone or laptop on the same Wi-Fi.
(Set the Pi's hostname to `flightboard` in Raspberry Pi Imager, or use the Pi's IP address.)
On your own computer it's http://localhost:8080/settings.

From there he can change the rare aircraft list, rows per page, page timing, read-aloud,
speech model, web search, the AI credit balance, the API keys, and live aircraft tracking,
and he can restart the board. Changes apply straight away and are saved to `config.json`.
API keys only ever show their last 4 characters.

## 6. The Qt app (alternative screen)

`qt/` holds a native Qt version of the screen. It shows the same board, with the same
Ask button and flip animation, using the same back end, so you can use either.

On your Mac:

    pip3 install PySide6
    python3 board.py                     # terminal 1: the back end
    python3 qt/board_app.py --type       # terminal 2: the Qt screen

`--type` makes ASK open a text box instead of using the mic (handy on a laptop).
F11 toggles full screen, Esc closes a question, Ctrl+Q quits.

On the Pi, `setup.sh` installs it too. Choose **Screen app → Qt app** on the settings page
and the screen swaps over within a few seconds. Switch back the same way.

## Tweaks

- `rows`: how many flights show per page (3 to 15). The text shrinks to fit above about 10.
- `rare_types`: any aircraft model containing one of these words is starred and
  gets the banner.
- `pages`: how many pages of arrivals, then of departures (1 to 4). Empty pages are skipped.
- `page_seconds`: how long each page shows before flipping.
- Everything above can also be changed on the settings page.
