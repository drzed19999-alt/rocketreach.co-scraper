# RocketReach scraper

Finds a company on RocketReach, saves its details, then lists its employees.
It can also search people by word. Results are saved as an HTML report, CSV (Excel) and JSON.

## Install (Windows)

Needs [Git](https://git-scm.com/download/win) and [Python 3.9+](https://www.python.org/downloads/).

```
git clone https://github.com/drzed19999-alt/rocketreach.co-scraper.git
```

## Use

- **run.bat**: installs what is missing, then shows a menu (search, sign in, results, update).
- **update.bat**: pulls the latest version. Your login and results are kept.

Command line:

```
.venv\Scripts\python rocketreach_scraper.py --company "exp realty" --pages all
.venv\Scripts\python rocketreach_scraper.py "plumber" --pages 5
```

## Proxy (optional)

Choose **Proxy** in the menu and paste `USER:PASSWORD:HOST:PORT` (or `HOST:PORT`).
It is saved in `proxy.txt` on that machine only; git ignores it. Installs do not use it.

## Notes

- Never shares or uploads `browser_profile/` (your login) or `output/` (results); git ignores both.
- Unlocks contacts ("Get Contact Info") only for the number you ask for. Each one uses your
  RocketReach allowance. When RocketReach greys the button out, it leaves it alone for 1
  minute, then longer each time (up to an hour), and goes on slower with the same person. If that
  never helps, the run stops: it does not go on collecting locked people.
- Skips people revealed in earlier runs: they are copied from the files in `output/`, so keep those.
- Opens every card, so all emails and phones, work history, education and skills are saved.
- Type `all` to unlock everyone on the pages you chose (50 people each).
- RocketReach's terms prohibit scraping without their written consent. Use at your own risk.
