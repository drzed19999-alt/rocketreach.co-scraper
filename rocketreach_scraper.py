"""
RocketReach DOM scraper: search word in, CSV + JSON out.

    python rocketreach_scraper.py --login            # once: sign in by hand
    python rocketreach_scraper.py "plumber"          # first 3 pages
    python rocketreach_scraper.py "plumber" --pages 10 --delay 8

It reads only what the results page shows your account. It never clicks
"Get Contact Info", so it never spends lookup credits: full emails/phones appear
only for contacts you have already looked up; others get the masked teaser.
"""

import argparse
import csv
import json
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

BASE = "https://rocketreach.co"
HERE = Path(__file__).resolve().parent
PROFILE_DIR = HERE / "browser_profile"  # holds your login session: keep private
OUTPUT_DIR = HERE / "output"
STATUS_FILE = HERE / "status.json"  # what the menu shows
PROXY_FILE = HERE / "proxy.txt"  # holds a password: keep private

FIELDS = [
    "id", "name", "title", "past_title", "company", "location",
    "emails", "phones", "email_teaser", "phone_teaser",
    "profile_url", "social_links", "keyword", "page",
]

# Runs in the page. Selectors come from RocketReach's ProfileResult component.
EXTRACT_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const text = (root, sel) => clean(root.querySelector(sel)?.textContent);
  const uniq = a => [...new Set(a.filter(Boolean))];

  return [...document.querySelectorAll('[data-profile-card-id]')].map(card => {
    const nameEl = card.querySelector('#profile-name');
    const box = nameEl?.parentElement;

    // Current title is a <p>; a past title is a <div> with a "(Past)" label.
    const titleEl = box && [...box.querySelectorAll('p.line-clamp-2')]
      .find(p => p !== nameEl);
    const pastEl = box?.querySelector('div > span.line-clamp-2');

    // Each value is rendered twice (mobile + desktop), hence uniq().
    const values = uniq([...card.querySelectorAll('[data-testid^="email-phone-text"]')]
      .map(e => clean(e.textContent)));
    const teaser = sel => uniq([...card.querySelectorAll(sel)]
      .map(e => clean(e.textContent)));

    const landing = card.querySelector('a[data-testid="rr-profile-landing-link"]');
    const social = [...card.querySelectorAll(
        'a[data-testid="social-button"], [data-testid="social-button"] a')]
      .map(a => a.href).filter(h => /^https?:/.test(h));

    return {
      id: card.getAttribute('data-profile-card-id'),
      name: clean(nameEl?.textContent),
      title: clean(titleEl?.textContent),
      past_title: clean(pastEl?.textContent),
      company: text(card, 'span.text-base.font-heavy-552'),
      location: text(card, 'div.medium-420.text-sm > span'),
      emails: values.filter(v => v.includes('@')),
      phones: values.filter(v => !v.includes('@') && /\d{3}/.test(v)),
      email_teaser: teaser('.teaser-emails'),
      phone_teaser: teaser('.teaser-phones'),
      profile_url: landing ? landing.href : '',
      social_links: uniq(social),
    };
  }).filter(r => r.name);
}
"""

# What is the page showing right now? null = still loading.
STATE_JS = r"""
() => {
  const body = document.body ? document.body.innerText : '';
  if (/just a moment|verify you are human|unusual traffic/i.test(document.title + ' ' + body)
      || document.querySelector('iframe[src*="challenges.cloudflare.com"]'))
    return 'challenge';
  if (document.querySelector('[data-profile-card-id] #profile-name')) return 'results';
  if (location.pathname.startsWith('/login')
      || /create your account/i.test(body)) return 'login';
  if (/no results found\. try clearing/i.test(body)) return 'empty';
  return null;
}
"""


CODES = {
    "gold": "38;2;242;183;5",  # OUTLAWS brand gold, #f2b705
    "white": "1;97", "dim": "2", "red": "91", "green": "92", "yellow": "93", "cyan": "96",
}


def paint(text, color, stream=None):
    """Colour text for a real console; plain when output goes to a file."""
    stream = stream or sys.stdout
    if "NO_COLOR" in os.environ or not (stream.isatty() or "FORCE_COLOR" in os.environ):
        return text
    return f"\x1b[{CODES[color]}m{text}\x1b[0m"


def clear():
    if sys.stdout.isatty():
        os.system("cls" if os.name == "nt" else "clear")


def rule():
    print(paint("─" * 60, "gold"))


def header(subtitle):
    rule()
    print(f"  {paint('$', 'gold')}  {paint('OUTLAWS', 'white')}   "
          f"{paint('· RocketReach', 'dim')}")
    print(f"  {paint(subtitle, 'dim')}")
    rule()


def fail(message):
    sys.exit(paint(f"\n  ERROR: {message}", "red", sys.stderr))


def print_table(rows, first_number):
    """One line per contact, cut to fit the window."""
    room = max(shutil.get_terminal_size((110, 30)).columns, 70) - 19
    widths = [room * 28 // 100, room * 38 // 100, room * 34 // 100]

    def cells(values):
        return "  ".join(
            (v if len(v) <= w else v[:w - 3] + "...").ljust(w)
            for v, w in zip(values, widths))

    print(paint(f"  {'#':>4}  {cells(['Name', 'Title', 'Company'])}  Info", "dim"))
    for number, r in enumerate(rows, first_number):
        found = [k for k, v in (("@", r["emails"]), ("tel", r["phones"])) if v]
        info = paint("+".join(found), "green") if found else paint("-", "dim")
        title = r["title"] or (r["past_title"] and f"{r['past_title']} (past)")
        print(f"  {paint(f'{number:>4}', 'gold')}  "
              f"{cells([r['name'], title, r['company']])}  {info}")
    print()


def ask(prompt):
    """input() that returns "" when nobody is at the keyboard."""
    lead = "\n" if prompt.startswith("\n") else ""
    try:
        return input(f"{lead}  {paint('>', 'gold')} {prompt.lstrip()}")
    except EOFError:
        print()
        return ""


def search_url(keyword, page_no, page_size):
    # `start` is a 1-based record offset, not a page number.
    start = (page_no - 1) * page_size + 1
    query = {"start": start, "pageSize": page_size, "keyword": keyword}
    return f"{BASE}/person?{urlencode(query)}"


def page_state(page, timeout=45):
    try:
        handle = page.wait_for_function(STATE_JS, timeout=timeout * 1000, polling=500)
        return handle.json_value()
    except PlaywrightTimeout:
        return "timeout"


def parse_proxy(line):
    """USER:PASSWORD:HOST:PORT or HOST:PORT, with an optional http:// prefix."""
    scheme, _, rest = line.strip().rpartition("://")
    parts = rest.split(":")
    # Never put the text itself in the error: it may contain a password.
    if len(parts) not in (2, 4) or not all(parts) or not parts[-1].isdigit():
        raise ValueError("Proxy must look like USER:PASSWORD:HOST:PORT or HOST:PORT.")
    proxy = {"server": f"{scheme or 'http'}://{parts[-2]}:{parts[-1]}"}
    if len(parts) == 4:
        proxy.update(username=parts[0], password=parts[1])
    return proxy


def load_proxy():
    if not PROXY_FILE.exists():
        return None
    line = PROXY_FILE.read_text(encoding="utf-8-sig").strip()
    return parse_proxy(line) if line else None


def set_proxy():
    line = ask("Paste USER:PASSWORD:HOST:PORT (or press Enter to remove the proxy): ").strip()
    if not line:
        PROXY_FILE.unlink(missing_ok=True)
        print("  No proxy saved. The browser will use the Windows settings.")
        return
    server = parse_proxy(line)["server"]
    PROXY_FILE.write_text(line, encoding="utf-8")
    print(paint(f"  Saved. The browser will use {server}", "green"))


def open_browser(pw, channel):
    PROFILE_DIR.mkdir(exist_ok=True)
    return pw.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        channel=channel,
        proxy=load_proxy(),
        headless=False,
        viewport={"width": 1440, "height": 900},
    )


def load_status():
    try:
        status = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        return status if isinstance(status, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(**changes):
    STATUS_FILE.write_text(json.dumps({**load_status(), **changes}), encoding="utf-8")


def do_login(ctx):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(f"{BASE}/login", wait_until="domcontentloaded")
    ask("\nSign in in the browser window, then press Enter here... ")
    print(paint("  Checking...", "dim"))
    page.goto(search_url("manager", 1, 10), wait_until="domcontentloaded", timeout=60_000)
    state = page_state(page)
    if state in ("results", "empty"):
        remember(signed_in=True)
        print(paint("  Signed in. You can now run a search.", "green"))
    elif state == "login":
        remember(signed_in=False)
        fail("RocketReach still shows you as signed out. Please try again.")
    else:
        print(paint(f"  Could not confirm the sign-in ({state}). Try a search.", "yellow"))


def save(rows, stem):
    OUTPUT_DIR.mkdir(exist_ok=True)
    json_path = OUTPUT_DIR / f"{stem}.json"
    csv_path = OUTPUT_DIR / f"{stem}.csv"
    json_path.write_text(
        json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    # utf-8-sig so Excel shows accented names correctly.
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: csv_cell(row[k]) for k in FIELDS})
    return csv_path


def csv_cell(value):
    text = "; ".join(value) if isinstance(value, list) else str(value)
    # Stop Excel from running scraped text (or "+1 555...") as a formula.
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def scrape(ctx, keyword, pages, page_size, delay, stem):
    """Returns (rows, error message or None). Saves after every page."""
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    rows, seen = [], set()

    for page_no in range(1, pages + 1):
        page.goto(search_url(keyword, page_no, page_size),
                  wait_until="domcontentloaded", timeout=60_000)
        state = page_state(page)

        if state == "challenge":
            ask("\nRocketReach wants a human check. Complete it in the "
                  "browser, then press Enter here... ")
            state = page_state(page)

        if state == "login":
            ask("\nYou are not signed in. Sign in in the browser window, "
                  "then press Enter here... ")
            page.goto(search_url(keyword, page_no, page_size),
                      wait_until="domcontentloaded", timeout=60_000)
            state = page_state(page)
        if state == "login":
            remember(signed_in=False)
            return rows, "Not signed in to RocketReach. Sign in first."
        if state == "empty":
            print(paint(f"  Page {page_no}: no more results.", "dim"))
            break
        if state != "results":
            shot = OUTPUT_DIR / f"{stem}_page{page_no}_problem.png"
            OUTPUT_DIR.mkdir(exist_ok=True)
            page.screenshot(path=str(shot))
            return rows, f"Page {page_no} did not load ({state}). Screenshot: {shot}"

        remember(signed_in=True)
        page.wait_for_timeout(1500)  # let contact details finish rendering
        fresh = [r for r in page.evaluate(EXTRACT_JS) if r["id"] not in seen]
        if not fresh:
            print(paint(f"  Page {page_no}: nothing new, stopping (end of results "
                        "or your plan's page limit).", "yellow"))
            break

        for row in fresh:
            seen.add(row["id"])
            row.update(keyword=keyword, page=page_no)
            rows.append(row)
        save(rows, stem)
        print(paint(f"  Page {page_no} of {pages}: {len(fresh)} contacts "
                    f"(total {len(rows)})", "gold"))
        print_table(fresh, len(rows) - len(fresh) + 1)

        if page_no < pages:
            time.sleep(delay + random.uniform(0, delay / 2))

    return rows, None


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


UPDATE_EXIT = 10  # tells run.bat to start update.bat


def draw_menu():
    status = load_status()
    try:
        proxy = load_proxy()
        proxy_text = (paint(proxy["server"].split("://")[1], "cyan") if proxy
                      else paint("none (Windows settings)", "dim"))
    except ValueError:
        proxy_text = paint("invalid, set it again", "red")
    dot = "●"
    account = {True: paint(f"{dot} signed in", "green"),
               False: paint(f"{dot} signed out", "red")}.get(
                   status.get("signed_in"), paint(f"{dot} not signed in yet", "dim"))
    if status.get("last_count"):
        last = (f"{status['last_count']} contacts · {status.get('last_keyword', '')} "
                f"· {status.get('last_time', '')}")
    else:
        last = "never scraped"
    behind = os.environ.get("RR_BEHIND", "0")

    def section(title):
        print(f"\n  {paint(title, 'dim')}")

    def item(key, label, note=""):
        note = f"  {paint('— ' + note, 'dim')}" if note else ""
        print(f"   {paint(key, 'gold')}  {label}{note}")

    clear()
    header("search word in, contacts out")
    print(f"  {paint('Proxy', 'dim')}     {proxy_text}")
    print(f"  {paint('Account', 'dim')}   {account}")
    print(f"  {paint('Last', 'dim')}      {paint(last, 'dim')}")
    if behind not in ("", "0"):
        print(f"  {paint('Update', 'dim')}    {paint('Update available: press 5', 'yellow')}")
    rule()
    section("SIGN IN")
    item("1", "RocketReach account", "opens a browser window")
    section("SCRAPE")
    item("2", "Search", "by word, saves CSV + JSON")
    section("DATA & SETTINGS")
    item("3", "Open results folder")
    item("4", "Proxy", "set / clear")
    item("5", "Update", "latest version from GitHub")
    print()
    item("0", "Exit")


def menu():
    screens = {"1": ["--login"], "2": [], "4": ["--set-proxy"]}
    while True:
        draw_menu()
        try:
            choice = input(f"\n  {paint('>', 'gold')} Select [0-5]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice == "0":
            return 0
        if choice == "5":
            return UPDATE_EXIT
        if choice == "3":
            OUTPUT_DIR.mkdir(exist_ok=True)
            os.startfile(OUTPUT_DIR)
        elif choice in screens:
            clear()
            try:
                guarded(screens[choice])
            except KeyboardInterrupt:
                print(paint("\n  Stopped. Finished pages are saved.", "yellow"))
            except SystemExit as e:
                if isinstance(e.code, str):
                    print(e.code)
            except Exception as e:  # keep the menu alive, but show what broke
                print(paint(f"\n  Unexpected error: {e}", "red"))
            # Results stay up until a key is pressed; the menu then clears them.
            ask("\nPress Enter to return to the menu ")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Scrape RocketReach search results.")
    ap.add_argument("keyword", nargs="?", help="search word or phrase")
    ap.add_argument("--login", action="store_true", help="sign in and save the session")
    ap.add_argument("--menu", action="store_true", help="show the menu")
    ap.add_argument("--set-proxy", action="store_true",
                    help="save a proxy for the browser (kept in proxy.txt)")
    ap.add_argument("--pages", type=positive_int, default=3, help="max pages (default 3)")
    ap.add_argument("--page-size", type=positive_int, default=10,
                    help="results per page (default 10)")
    ap.add_argument("--delay", type=float, default=5,
                    help="seconds between pages, minimum 3 (default 5)")
    ap.add_argument("--channel", choices=["chrome", "msedge"],
                    help="use installed Chrome/Edge instead of Playwright's Chromium")
    args = ap.parse_args(argv)

    if args.menu:
        sys.exit(menu())

    if args.set_proxy:
        header("proxy for the scraper's browser")
        set_proxy()
        return

    keyword = (args.keyword or "").strip()
    header("sign in to RocketReach" if args.login else "search RocketReach")
    if not args.login and not keyword:
        keyword = ask("Search word: ").strip()
        if not keyword:
            fail("A search word is required.")
        answer = ask(f"How many pages? [{args.pages}]: ").strip()
        if answer.isdigit() and int(answer) > 0:
            args.pages = int(answer)

    error = None
    with sync_playwright() as pw:
        ctx = open_browser(pw, args.channel)
        try:
            if args.login:
                do_login(ctx)
            if keyword:
                slug = re.sub(r"[^\w-]+", "_", keyword).strip("_") or "search"
                stem = f"{slug}_{time.strftime('%Y%m%d_%H%M%S')}"
                rows, error = scrape(ctx, keyword, args.pages, args.page_size,
                                     max(args.delay, 3), stem)
                if rows:
                    remember(last_keyword=keyword, last_count=len(rows),
                             last_time=time.strftime("%d %b %H:%M"))
                    print(paint(f"\n  Saved {len(rows)} contacts to "
                                f"{OUTPUT_DIR / (stem + '.csv')}", "green"))
                elif not error:
                    print(paint("  No contacts found.", "yellow"))
        finally:
            ctx.close()

    if error:
        fail(error)


def guarded(argv=None):
    """main(), with expected problems shown as one plain line."""
    try:
        main(argv)
    except ValueError as e:
        fail(e)
    except PlaywrightError as e:
        reason = re.search(r"net::(ERR_\w+)", str(e))
        if not reason:
            raise
        fail(f"The browser could not connect ({reason[1]}). "
             "Check the internet connection and the proxy.")


if __name__ == "__main__":
    os.system("")  # turns on colour codes in older Windows consoles
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # odd characters must not crash
    guarded()
