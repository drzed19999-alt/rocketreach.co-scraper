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
import random
import re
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


def ask(prompt):
    """input() that returns "" when nobody is at the keyboard."""
    try:
        return input(prompt)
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
        print("No proxy saved. The browser will use the Windows settings.")
        return
    server = parse_proxy(line)["server"]
    PROXY_FILE.write_text(line, encoding="utf-8")
    print(f"Saved. The browser will use {server}")


def open_browser(pw, channel):
    PROFILE_DIR.mkdir(exist_ok=True)
    return pw.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        channel=channel,
        proxy=load_proxy(),
        headless=False,
        viewport={"width": 1440, "height": 900},
    )


def do_login(ctx):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(f"{BASE}/login", wait_until="domcontentloaded")
    ask("\nSign in in the browser window, then press Enter here... ")
    print("Session saved. You can now run a search.")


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
            return rows, "Not signed in. Run with --login first."
        if state == "empty":
            print(f"Page {page_no}: no more results.")
            break
        if state != "results":
            shot = OUTPUT_DIR / f"{stem}_page{page_no}_problem.png"
            OUTPUT_DIR.mkdir(exist_ok=True)
            page.screenshot(path=str(shot))
            return rows, f"Page {page_no} did not load ({state}). Screenshot: {shot}"

        page.wait_for_timeout(1500)  # let contact details finish rendering
        fresh = [r for r in page.evaluate(EXTRACT_JS) if r["id"] not in seen]
        if not fresh:
            print(f"Page {page_no}: nothing new, stopping "
                  "(end of results or your plan's page limit).")
            break

        for row in fresh:
            seen.add(row["id"])
            row.update(keyword=keyword, page=page_no)
            rows.append(row)
        save(rows, stem)
        print(f"Page {page_no}: {len(fresh)} contacts (total {len(rows)})")

        if page_no < pages:
            time.sleep(delay + random.uniform(0, delay / 2))

    return rows, None


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main():
    ap = argparse.ArgumentParser(description="Scrape RocketReach search results.")
    ap.add_argument("keyword", nargs="?", help="search word or phrase")
    ap.add_argument("--login", action="store_true", help="sign in and save the session")
    ap.add_argument("--set-proxy", action="store_true",
                    help="save a proxy for the browser (kept in proxy.txt)")
    ap.add_argument("--pages", type=positive_int, default=3, help="max pages (default 3)")
    ap.add_argument("--page-size", type=positive_int, default=10,
                    help="results per page (default 10)")
    ap.add_argument("--delay", type=float, default=5,
                    help="seconds between pages, minimum 3 (default 5)")
    ap.add_argument("--channel", choices=["chrome", "msedge"],
                    help="use installed Chrome/Edge instead of Playwright's Chromium")
    args = ap.parse_args()

    if args.set_proxy:
        set_proxy()
        return

    keyword = (args.keyword or "").strip()
    if not args.login and not keyword:
        keyword = ask("Search word: ").strip()
        if not keyword:
            ap.error("a search word is required")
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
                    print(f"\nSaved {len(rows)} contacts to {OUTPUT_DIR / (stem + '.csv')}")
                elif not error:
                    print("No contacts found.")
        finally:
            ctx.close()

    if error:
        sys.exit(f"ERROR: {error}")


if __name__ == "__main__":
    try:
        main()
    except ValueError as e:
        sys.exit(f"ERROR: {e}")
    except PlaywrightError as e:
        reason = re.search(r"net::(ERR_\w+)", str(e))
        if not reason:
            raise
        sys.exit(f"ERROR: The browser could not connect ({reason[1]}). "
                 "Check the internet connection and the proxy.")
