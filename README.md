# Run Log

A personal running dashboard for your Garmin data. It copies your runs from Garmin Connect into a local database, keeps it up to date automatically, and shows it in a web page on your own computer: weekly distance and pace, time in heart rate zones, easy/tempo/threshold/hard run types, personal bests, and same-route comparisons on a map. You can pick any date range. Everything stays on your machine.

It also runs a **training plan**: it ticks off each session as your runs sync from Garmin, and sends the coming week's workouts, with pace targets, to your Garmin calendar and watch. See [Training plan](#training-plan).

Built with Python (Flask and SQLite) and a single-page HTML dashboard, with no account or subscription beyond your Garmin login. [Try the live demo](https://gg9761.github.io/Run-Log/) with sample data: the dashboard, the training plan and the plan creator.

## Two ways to run it

- **On your computer.** Run it when you want to look at your runs. Simple to set up, but it only updates while your computer is on. See [Before you start](#before-you-start-python-with-anaconda) (if you use Anaconda), [Set up](#set-up) and [See it in the dashboard](#see-it-in-the-dashboard).
- **On a Raspberry Pi (always on).** A small computer that stays on at home, syncs by itself around the clock, and that you can open from your phone anywhere through Tailscale, with nothing exposed to the internet. See [Running it on a Raspberry Pi](#running-it-on-a-raspberry-pi).

Both use your own Garmin account and keep your data on your own hardware.

## Garmin import (backend)

Logs in to your Garmin Connect account, then copies your runs, heart rate
zone times and route lines into a local database (`runs.db`).

This uses the unofficial `garminconnect` library. It can break when Garmin
changes its login, and it sits outside Garmin's official terms. Your password
is never saved. Garmin's login tokens are saved in `~/.garminconnect`, so treat
that folder like a password and never share or commit it.

Needs Python 3.12 or later.

## Screenshots

These use made-up sample runs. You can try the same thing in the [live demo](https://gg9761.github.io/Run-Log/).

![Overview: this week, distance per week, last 4 weeks](screenshots/1-overview.png)

![Tap a week for its stats, zone split and runs](screenshots/2-week-detail.png)

![Pick your own dates](screenshots/3-custom-dates.png)

![Time in heart rate zones](screenshots/4-heart-rate-zones.png)

![Easy, tempo, threshold and hard runs](screenshots/5-run-types.png)

![Compare the same route, tempo runs only](screenshots/6-route-comparison.png)

![Training plan: this week's sessions ticked off from Garmin, and planned vs run distance per week](screenshots/7-training-plan.png)

## Before you start: Python with Anaconda

Run Log needs Python 3.12 or later. If you use Anaconda (common on university and
work computers), give Run Log its own **conda environment**: a separate box with its
own Python and packages, so nothing clashes with your other projects and you never
install into Anaconda's `base`. If you don't use Anaconda, skip to [Set up](#set-up).

**Once, to create the environment**

1. Install [Anaconda](https://www.anaconda.com/download) or the smaller
   [Miniconda](https://docs.anaconda.com/miniconda/) if you haven't already.
2. Open **Anaconda Prompt** (Windows: Start menu, type "Anaconda Prompt"). On a Mac or
   Linux, open Terminal instead.
3. Create an environment called `runlog` with its own Python, and switch to it:
   ```
   conda create -n runlog python=3.12 -y
   conda activate runlog
   ```
   The start of the prompt changes from `(base)` to `(runlog)`.
4. Go to your Run Log folder. On Windows, add `/d` if it's on another drive, and keep
   the quotes if the path has spaces:
   ```
   cd /d "E:\path\to\Run-Log"
   ```
   On a Mac or Linux: `cd ~/path/to/Run-Log`
5. Install Run Log's packages into the environment:
   ```
   pip install -r requirements.txt
   ```
   Use `pip` here, inside the activated environment. Some of these packages aren't
   available from conda, and pip installs them into `runlog` only.

Then carry on from [Use it](#use-it).

**Every time after that**

Open Anaconda Prompt, then:
```
conda activate runlog
cd /d "E:\path\to\Run-Log"
python server.py
```
If a command says a module isn't found, check the prompt starts with `(runlog)`.

**Useful conda commands**

| Command | What it does |
|---|---|
| `conda env list` | lists your environments (the active one has a `*`) |
| `conda activate runlog` | switches to Run Log's environment |
| `conda deactivate` | goes back to `base` |
| `pip install --upgrade garminconnect curl_cffi` | updates the Garmin library (run inside `runlog`) |
| `conda env remove -n runlog` | deletes the environment; your runs in `runs.db` are not touched |

## Set up

If you made the conda environment above, you've already done this: skip to
[Use it](#use-it). Otherwise, make a standard Python virtual environment in the
Run Log folder:

```
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Activate it again (the second line) each time you open a new terminal.

## Use it

1. **Log in once:** `python garmin_sync.py login`
   Enter your Garmin email and password. If you use two-step verification,
   enter the code when asked.
2. **Check the data format:** `python garmin_sync.py inspect`
   Prints the raw data for your latest run. If you see `zoneNumber` and
   `secsInZone` in the HR ZONES section, zones will import correctly. If the
   names differ, the import code in `garmin_sync.py` will need adjusting to match.
3. **Import your runs:** `python garmin_sync.py sync`
   Fetches the last 365 days. For a longer history use
   `python garmin_sync.py sync --since 2022-01-01`
   It pauses between requests, so a big history takes a while. You can stop it
   (Ctrl+C) and run it again: it carries on where it left off.
4. **See what you've got:** `python garmin_sync.py summary`

Run `sync` again whenever you want to pick up new runs.

## See it in the dashboard

1. Install the requirements once: `pip install -r requirements.txt`
2. Start the dashboard: `python server.py`
3. Open http://127.0.0.1:5000 in your browser.

The page shows:
- **a time window you can change**: 4 weeks, 12 weeks (the default), 6 months, 12 months, all time, or Custom with your own from and to dates. Up to about 7 months it shows one bar per week, up to about 4 years one per month, beyond that one per year. With custom dates, weeks at the edges only count runs inside your dates. Personal bests are always all-time; the route comparison has an All time / Selected range switch
- distance per week, with every week labelled and the distance on each bar
- **tap any bar** (week, month or year, in any chart, or a week in the 4-week table) for its stats, zone split and runs
- a **last 4 weeks** summary compared with the 4 weeks before
- pace trend, with the pace for each week
- time in heart rate zones 1 to 5, per week
- **types of run** per week (see below)
- personal bests: 1K, 5K, 10K, half marathon and marathon
- same-route comparisons, with a **map** of the route
- your recent runs

The server only listens on your own computer and has no login, so don't put it
online. To reach it from your phone from anywhere, run it on an always-on
Raspberry Pi with Tailscale instead — see [Running it on a Raspberry Pi](#running-it-on-a-raspberry-pi).

### Automatic sync

While `server.py` is running it checks Garmin for new runs straight away and then
every 30 minutes, fetches anything new (runs, zones, routes), regroups routes and
refreshes the page by itself. The line under the title shows when it last checked.
Press **Sync now** to check immediately.

- `python server.py --sync-every 720` checks every 12 hours instead.
- `python server.py --sync-every 0` turns automatic checking off.

Garmin can't tell us the moment you finish a run, so this works by checking
regularly. A run shows up after your watch has synced to the Garmin Connect app.
It only works while your computer is on and the server is running. If Garmin
stops working, it says so on the page (and uses files in the `exports` folder
if you have put any there). If your Garmin login expires, run
`python garmin_sync.py login` again.

### Types of run

Each run is labelled from its time in heart rate zones:
- **Easy**: at least 70% of the run in zones 1 and 2
- otherwise the zone with the most time decides: zone 3 is **tempo**, zone 4 is
  **threshold**, zone 5 is **hard effort**

Runs with no zone data are left out. To change the 70%, edit `EASY_SHARE` near the
top of the script in `dashboard.html`.

### Personal bests

The server asks Garmin for its own personal records (fastest 1K, 5K, 10K, half
marathon, marathon) when new runs arrive. Where it has one, the page marks it
"Garmin record". Otherwise it shows an estimate from your average pace on runs
at least that long, marked "estimated", which will be slower than a true best.
If you never see "Garmin record", run `python garmin_sync.py inspect` and send
the PERSONAL RECORDS part so the format can be checked.

### Maps

The route map uses Leaflet and OpenStreetMap, loaded from the internet by your
browser. That means OpenStreetMap can see which area you look at. If the map can't
load (for example offline), the page shows a simple outline of the route instead.

### Same-route matching

Two runs count as the same route when they have a similar length, start in nearly
the same place, follow the same path and go in the same direction. A loop run the
other way round counts as a different route.
`python analysis.py routes` lists what it found, and
`python analysis.py rename 3 "Park loop"` renames route 3 (your name is kept
the next time routes are matched). If one route is split in two, loosen the
numbers at the top of `analysis.py`.

## Training plan

Open `/plan` on the dashboard, or press **Training plan →** at the top. It follows a
week-by-week plan written in `plan.json` and shows:

- **days to race day**, the goal time and goal pace
- **this week's sessions**, ticked off automatically after each Garmin sync. A run
  counts as done at 80% of its planned distance, and a run done on another day of
  the same week still counts. Bike and strength sessions tick off if you record them
  on your watch; anything else you can mark done or skipped by hand
- **planned vs run distance** for every week of the plan, and every week's sessions
  at a glance
- **an injury check-in**: a daily 0-10 pain score that turns the week green, amber
  or red. Amber drops the week's target to the previous week's distance
- **edit sessions**: change any session's type, date, distance, pace, workout steps or
  notes, add new sessions or delete them, and reset to the original plan. Workout steps
  use a short form such as `3km wu, 5x(1km @T, 90s jog), 2km cd`
- **swap days**: swap any day with another day in the same week, rest days included
- **an every-other-day mode** for the early weeks: a switch that replaces back-to-back
  run days with fewer, longer runs, where the plan has that version
- your training paces and strength sessions

### Making a plan

Open **Create a new plan** on the plan page (or `/plan/new`). Choose a marathon or half
marathon and fill in the race date,
goal time, current and peak weekly distance (a peak is suggested from your goal time),
how many weeks, deload weeks, taper, and what each day of the week is for: easy, long
run, workout, marathon-pace run, cross-training or rest, plus strength days. Paces come
from your goal time, from a recent race, or your own. The whole plan builds live beside
the form: phases, weekly distance, every session. Nothing changes until you press
**Use this plan** and confirm; your current plan is backed up to `plan-backups/` first.

### Workouts on your watch

The plan can put the coming week's runs and bike sessions on your Garmin Connect
calendar as structured workouts with pace targets. Your watch picks them up at its
next sync. On a Forerunner, add the Calendar glance to see them, then choose
**Do Workout** on the day.

- `python plan.py push --days 7` sends the next 7 days once.
- `python server.py --push-days 7` keeps the next 7 days on your calendar by itself:
  it checks every 6 hours, and straight after you swap days or change mode.
- `python plan.py unpush` removes the upcoming workouts it sent. They're all named
  "LM …" so they're easy to spot in Garmin Connect.

Sessions you don't want on the watch (for example a club run where someone else
sets the session) can be marked `"nopush": true` in `plan.json`.

### Your plan file

`plan.json` is personal, so it isn't in this repo. Keep it next to `server.py` (on a
Pi, copy it across with `scp`). It holds the race date, goal time, paces, the
check-in rules and each week's sessions; change a pace once and every workout that
uses it changes. [PLAN.md](PLAN.md) explains the file and lists every `plan.py`
command. Ticks, check-ins, edits and swaps are stored in `runs.db`, so your plan file
stays as you wrote it.

## Automatic backup: exported files

If the Garmin login stops working, `sync` notices and switches to importing
files from the `exports` folder instead. It says so clearly, and carries on
with the same database, so nothing else changes. The files can be `.fit`,
`.gpx` or `.zip` files containing them. It never imports the same file or
the same run twice, even if a run arrives from both sources.

The one manual part is getting the files. In Garmin Connect on the web, open a
run and use the gear/menu icon on the activity page: "Export Original" (a zip
with a .fit file) or "Export to GPX". For your full history, look for "Export
Your Data" in your Garmin account's Data Management page. Put the files in
`exports` and run `python garmin_sync.py sync` again, or just
`python garmin_sync.py import-files`.

Useful options:
- `sync --no-fallback` stops with an error instead of switching.
- `sync --folder some_folder` or `import-files --folder some_folder` uses a different folder.

**Zones from files:** Files hold heart rate readings, not zone times, so the
script works zone times out from your zone limits. It reuses the limits from an
earlier Garmin import if it has them. Otherwise copy `zones.example.json` to
`zones.json` and enter the lower heart rate limit of each zone from your Garmin
settings. Without them, runs still import but without zone times.

**Limits of file import:** Start times come from the file's UTC time, so local
times are approximate. Elevation from GPX files is rough. FIT files are more accurate.

## Troubleshooting

- **"Couldn't log in with saved tokens"**: run the `login` command again.
- **Login fails after working before**: Garmin may have changed something.
  Update the library with `pip install --upgrade garminconnect curl_cffi`.
- **Some runs say "skipped"**: they'll be retried on the next `sync`.
- **".fit" files fail**: make sure `fitdecode` is installed (`pip install -r requirements.txt`).

## Running it on a Raspberry Pi

Put it on a Raspberry Pi that stays on at home, so it syncs around the clock and
you can open it from your phone anywhere. It uses Tailscale (free), so nothing is
exposed to the public internet. A Pi 3, 4 or newer is plenty. Allow about an hour.

The steps, in short:

1. **Flash the card.** Use Raspberry Pi Imager to write **Raspberry Pi OS Lite (64-bit)**. In its settings, set the hostname, a username and password, your Wi-Fi, the time zone, and turn on SSH.
2. **Connect** from your computer: `ssh YOURNAME@YOURHOST.local`
3. **Install the basics:** `sudo apt update && sudo apt full-upgrade -y` then `sudo apt install -y git python3-venv python3-pip`
4. **Get the project:** `git clone https://github.com/gg9761/Run-Log.git run-log && cd run-log`
5. **Make the environment:** `python3 -m venv .venv && source .venv/bin/activate && python -m pip install -r requirements.txt`
6. **Log in to Garmin and import:** `python garmin_sync.py login` then `python garmin_sync.py sync`
7. **Start it automatically on boot** with a small systemd service. Add `--push-days 7` to its start command to keep your training plan's workouts on your watch.
8. **Install Tailscale** on the Pi and your phone, then open the Pi's Tailscale address on the phone and "Add to Home Screen".

**[PI_SETUP.md](PI_SETUP.md) has the full copy-and-paste walkthrough**, including the service file, the Tailscale commands, everyday commands and troubleshooting.

## Sharing this project

- **Live demo:** the `docs/` folder holds demo versions of the dashboard (`index.html`), the training plan (`plan.html`) and the plan creator (`creator.html`), all with made-up sample data. The plan demo shifts its dates so it always looks like the current week. In your GitHub repo, go to Settings → Pages, choose "Deploy from a branch", branch `main`, folder `/docs`. After a minute the demo is at `https://gg9761.github.io/Run-Log/`.
- **Running it with their own data:** a friend downloads the repo, runs `pip install -r requirements.txt`, `python garmin_sync.py login`, `python garmin_sync.py sync`, then `python server.py`. It uses their own Garmin account and keeps everything on their computer.
- **Never commit personal data.** `.gitignore` already excludes `runs.db`, `zones.json`, `plan.json`, `exports/` and the Garmin login tokens. The real dashboard needs the local server, so it can't be hosted on GitHub Pages with live data.
