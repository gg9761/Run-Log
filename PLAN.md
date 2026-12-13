# Training plan

Open `/plan` on the dashboard (or tap **Training plan →**). It shows:

- **Days to race**, goal time and goal pace.
- **Injury check-in**: a daily pain score (0-10; the question is set in plan.json), and whether yesterday's discomfort settled by morning. Green, amber or red, with what to do. Amber drops this week's target to last week's volume.
- **This week**: each session with a tick once Garmin syncs. Runs count as done at 80% of the planned distance. A run done on a different day of the same week still counts. Gym bike and strength sessions tick off if you record them on the watch (indoor cycling or strength). Anything else you can mark by hand.
- **Every other day**: a switch for December and January that removes back-to-back run days (three longer runs: Wednesday club, Friday, Sunday; bike and core between). Garmin updates when you switch. February onwards is the full plan either way.
- **Edit sessions**: tap a session, then **Edit** to change its type, date (any day in the plan), title, distance and pace, workout steps, whether it goes to the watch, and notes. **+ Add a session** adds one; **Delete session** removes it (tap twice); **Reset to plan** undoes your edits. Edits are kept in `runs.db`, so `plan.json` never changes, and Garmin follows straight away.
- **Swap days**: open a day (today or later) and swap it with another day in the same week, rest days included. Garmin workouts move with it when automatic sending is on (or run `python plan.py push`). "Undo swaps" puts the week back.
- **Weekly volume**: planned vs run. Tap a week to open it.
- **Send to Garmin**: puts the next 7 days of runs and bike sessions on your Garmin Connect calendar with pace targets. Your watch picks them up at its next sync (Training → Workouts or the morning "today's workout").
- **Paces** and the **strength** sessions.

## Set-up on the Pi

1. Put the new and changed files into your `Run-Log` folder on the PC and push them to GitHub as usual:
   `plan.py`, `plan.html`, `PLAN.md`, `server.py`, `garmin_sync.py`, `dashboard.html`, `_.gitignore`.
   Keep `plan.json` off GitHub (it's personal). Copy it straight to the Pi instead, from PowerShell on your PC:
   ```
   scp "$HOME\Downloads\plan.json" YOURNAME@YOURHOST:~/run-log/plan.json
   ```
2. On the Pi:
   ```
   cd ~/run-log
   git pull
   source .venv/bin/activate
   pip install --upgrade garminconnect curl_cffi
   ```
3. Send the first week to Garmin by hand, then check the Garmin Connect calendar:
   ```
   python plan.py push --days 7
   ```
4. Turn on automatic sending (keeps the next 7 days on the calendar, checks every 6 hours):
   ```
   sudo sed -i 's/server.py --allow-host/server.py --push-days 7 --allow-host/' /etc/systemd/system/runlog.service
   sudo systemctl daemon-reload
   sudo systemctl restart runlog
   systemctl status runlog
   ```
5. On your phone, open your Pi's Tailscale address with `/plan` on the end.

## Making a new plan

**Create a new plan** on the plan page opens the plan creator. It builds a whole marathon or half-marathon plan from your answers and shows it before anything is saved. **Use this plan** (tap twice) replaces `plan.json`; the old one is copied to `plan-backups/` first, and your edits, swaps and hand-ticks from the old plan are cleared unless you untick that box. Check-ins and synced runs are kept.

Cross-training sessions (bike, rowing, swimming, elliptical) tick off from any of those activities on your watch. They aren't sent to the watch as workouts, since the activity varies.

## Changing the plan

Everything is in `plan.json`:

- `race_date`: London 2027 is split over Saturday 24 and Sunday 25 April. If you're given Saturday, change it to `2027-04-24`. Race-week sessions move with it.
- `paces`: change a pace once and every workout that uses it changes. With automatic sending on, workouts already on your Garmin calendar are replaced.
- Sessions: each week has `tue` … `sun` lists. `km` is the planned distance and `steps` is what goes to the watch.

## Workout steps

The steps box takes a short form, separated by commas:

| You type | Means |
|---|---|
| `3km wu` / `2km cd` | warm-up / cool-down by distance |
| `10min wu` / `10min cd` | warm-up / cool-down by time |
| `10km @easy` or just `10km` | run at a pace from the paces table (easy if none) |
| `8min @T` | run for a time at a pace |
| `400m @I` | metres work too |
| `90s jog` / `2min` / `200m jog` | recovery jog (a time with no pace is a jog) |
| `5x(1km @T, 90s jog)` | repeats; can be nested once |
| `6 strides` | 20 s strides with 60 s jog between |

Example: `3km wu, 5x(1km @T, 90s jog), 2km cd`. The page shows the total distance as you type. Paces are the names in the paces table (`easy`, `MP`, `HMP`, `T`, `10K`, `I`, `3K`, …), in any case.

## Commands

```
python plan.py show                 this week in the terminal
python plan.py push --days 14       send two weeks to Garmin
python plan.py unpush               remove upcoming workouts this app sent (named "LM W…")
python plan.py checkin 2 --settled  log a check-in from the terminal
python plan.py preview 10 tue       print the Garmin workout for week 10 Tuesday
python plan.py mode alt             every-other-day weeks (December/January)
python plan.py mode normal          back to the full plan
python plan.py swap 2026-12-15 2026-12-19   swap two days of the same week
python plan.py unswap 2026-12-15    undo the swaps in that week
```

Check-ins and ticks are stored in `runs.db`, which stays on the Pi and isn't committed.
