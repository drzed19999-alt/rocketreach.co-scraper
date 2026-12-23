"""
RocketReach DOM scraper: search word in, HTML report + CSV + JSON out.

    python rocketreach_scraper.py --login            # once: sign in by hand
    python rocketreach_scraper.py --company "exp realty" --pages all
    python rocketreach_scraper.py "plumber"          # people, first 3 pages
    python rocketreach_scraper.py "plumber" --pages 10 --delay 8

Locked contacts show only a partial email or phone. Unlocking one clicks
"Get Contact Info", which uses your RocketReach allowance, so it happens only for
the number of contacts you ask for (--unlock N, default none).
"""

import argparse
import csv
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from report import build_report

BASE = "https://rocketreach.co"
HERE = Path(__file__).resolve().parent
PROFILE_DIR = HERE / "browser_profile"  # holds your login session: keep private
OUTPUT_DIR = HERE / "output"
STATUS_FILE = HERE / "status.json"  # what the menu shows
PROXY_FILE = HERE / "proxy.txt"  # holds a password: keep private

FIELDS = [
    "id", "name", "title", "past_title", "company", "location",
    "emails", "phones", "email_teaser", "phone_teaser",
    "jobs", "education", "skills", "credentials",
    "profile_url", "social_links", "keyword", "page",
]
LIST_FIELDS = ["emails", "phones", "email_teaser", "phone_teaser", "jobs",
               "education", "skills", "credentials", "social_links"]

# Runs once per result card. Selectors come from RocketReach's ProfileResult component.
EXTRACT_JS = r"""
card => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const text = (root, sel) => clean(root.querySelector(sel)?.textContent);
  const uniq = a => [...new Set(a.filter(Boolean))];

  const nameEl = card.querySelector('#profile-name');
  // The name sits in its own tooltip wrapper, so go up to the text column.
  const box = nameEl?.closest('.flex-col.overflow-hidden') || card;

  // Current title is a <p>; a past title is a <div> with a "(Past)" label.
  const titleEl = [...box.querySelectorAll('p.line-clamp-2')]
    .find(p => p !== nameEl);
  const pastEl = box.querySelector('div > span.line-clamp-2');

  // Each value is rendered twice (mobile + desktop), hence uniq().
  const values = uniq([...card.querySelectorAll('[data-testid^="email-phone-text"]')]
    .map(e => clean(e.textContent)));
  // Locked contacts: "@yahoo.com" or "+351 916 912XXXX".
  const partial = uniq([...card.querySelectorAll(
      '[data-onboarding-id$="-info-teaser"] span, [data-onboarding-id$="-section-teaser"] span')]
    .map(e => clean(e.textContent)));

  const landing = card.querySelector('a[data-testid="rr-profile-landing-link"]');
  const social = [...card.querySelectorAll(
      'a[data-testid="social-button"], [data-testid="social-button"] a')]
    .map(a => a.href);
  // Most link buttons carry no address: they open it from code. Ask each one,
  // with window.open swapped out so that nothing really opens.
  const realOpen = window.open;
  window.open = url => { social.push(String(url)); return null; };
  try {
    card.querySelectorAll('button[data-testid="social-button"]')
      .forEach(b => b.dispatchEvent(new MouseEvent('click', {bubbles: false})));
  } finally {
    window.open = realOpen;
  }

  // Only present once the card is open. Each block is marked by its icon.
  const block = icon => {
    const li = card.querySelector('li i.' + icon)?.closest('li');
    return li ? uniq([...li.querySelectorAll('ol li')].map(e => clean(e.textContent))) : [];
  };

  return {
    id: card.getAttribute('data-profile-card-id'),
    name: clean(nameEl?.textContent),
    title: clean(titleEl?.textContent),
    past_title: clean(pastEl?.textContent),
    company: text(card, 'span.text-base.font-heavy-552'),
    location: text(card, 'div.medium-420.text-sm > span'),
    emails: values.filter(v => v.includes('@')),
    phones: values.filter(v => !v.includes('@') && /\d{3}/.test(v)),
    email_teaser: partial.filter(v => /^\S*@\S+\.\S+$/.test(v)),
    phone_teaser: partial.filter(v => /\d.*XX/.test(v)),
    jobs: block('fa-briefcase'),
    education: block('fa-graduation-cap'),
    skills: uniq(block('fa-book').join(', ').replace(/^Skills - /, '')
      .replace(/\.$/, '').split(', ')),
    credentials: block('fa-medkit'),
    profile_url: landing ? landing.href : '',
    social_links: uniq(social.filter(h => /^https?:/.test(h))),
  };
}
"""

COMPANY_CARD = '[data-test-id="company_card_container"]'

# Runs on one company card, closed or open (RocketReach's CompanyResult).
COMPANY_JS = r"""
card => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const text = sel => clean(card.querySelector(sel)?.textContent);
  const part = name => `[data-test-id="company_card_${name}"]`;

  const info = {};
  for (const li of card.querySelectorAll('.company-result-expandable__info-item')) {
    const label = clean(li.querySelector('strong')?.textContent);
    const value = clean(li.querySelector(':scope > div:last-child')?.textContent)
      .replace(/\s*\((view full list|view more|view less|show more|show less|show fewer)\)/gi, '');
    if (label && value) info[label] = value;
  }
  const landing = card.querySelector('a[data-testid="rr-company-landing-link"]');
  const employees = card.querySelector('a[title^="Search for"][href*="/person"]');
  return {
    name: text(part('main_info') + ' p.font-heavy'),
    category: text(part('main_info') + ' p.font-normal-420'),
    website: text(part('website') + ' a'),
    location: text(part('location')),
    employees: text(part('num_employees')),
    revenue: text(part('revenue')),
    info,
    departments: [...card.querySelectorAll('.rr-dept-drilldown-pie-chart-content-legend-item')]
      .map(e => ({
        name: clean(e.querySelector('.rr-dept-drilldown-pie-chart-content-legend-text')?.textContent),
        share: clean(e.querySelector('.rr-dept-drilldown-pie-chart-content-legend-pct')?.textContent),
      })).filter(d => d.name),
    profile_url: landing ? landing.href : '',
    social_links: [...new Set([...card.querySelectorAll(
        'a[data-testid="social-button"], [data-testid="social-button"] a')]
      .map(a => a.href).filter(h => /^https?:/.test(h)))],
    employees_url: employees ? employees.href : '',
  };
}
"""

# What is the page showing right now? null = still loading.
STATE_JS = r"""
() => {
  const body = document.body ? document.body.innerText : '';
  if (/just a moment|verify you are human|unusual traffic/i.test(document.title + ' ' + body)
      || document.querySelector('iframe[src*="challenges.cloudflare.com"]'))
    return 'challenge';
  if (document.querySelector(
      '[data-profile-card-id] #profile-name, [data-test-id="company_card_container"]'))
    return 'results';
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


def print_contact(number, r):
    title = r["title"] or (r["past_title"] and f"{r['past_title']} (past)")
    print(f"  {paint(f'{number:>4}', 'gold')}  {paint(r['name'], 'white')}"
          + (f"  {title}" if title else ""))
    place = " · ".join(v for v in (r["company"], r["location"]) if v)
    if place:
        print(f"        {paint(place, 'dim')}")
    found = r["emails"] + r["phones"]
    if found:
        print(f"        {paint('  '.join(found), 'green')}")
    elif r["email_teaser"] or r["phone_teaser"]:
        locked = "  ".join(r["email_teaser"] + r["phone_teaser"])
        print(f"        {paint('locked: ' + locked, 'dim')}")
    extra = [f"{len(r[k])} {k}" for k in ("jobs", "education", "skills") if r[k]]
    if extra:
        print(f"        {paint('+ ' + ', '.join(extra), 'dim')}")
    sys.stdout.flush()


def print_company(c):
    print(f"\n  {paint(c['name'], 'gold')}  {paint(c['category'], 'dim')}")
    basics = {"Website": c["website"], "Location": c["location"],
              "Employees": c["employees"], "Revenue": c["revenue"]}
    for label, value in {**basics, **c["info"]}.items():
        if value:
            short = value if len(value) <= 90 else value[:87] + "..."
            print(f"  {paint(label.ljust(13), 'dim')} {short}")
    if c["departments"]:
        shares = ", ".join(f"{d['name']} {d['share']}".strip() for d in c["departments"])
        print(f"  {paint('Departments'.ljust(13), 'dim')} {shares}")
    sys.stdout.flush()


def ask(prompt):
    """input() that returns "" when nobody is at the keyboard."""
    lead = "\n" if prompt.startswith("\n") else ""
    try:
        return input(f"{lead}  {paint('>', 'gold')} {prompt.lstrip()}")
    except EOFError:
        print()
        return ""


def search_url(kind, keyword, page_size):
    return f"{BASE}/{kind}?" + urlencode(
        {"start": 1, "pageSize": page_size, "keyword": keyword})


def at_page(url, page_no, page_size):
    """The same search, moved to another page."""
    parts = urlparse(url)
    # `start` is a 1-based record offset, not a page number.
    query = [("start", (page_no - 1) * page_size + 1), ("pageSize", page_size)]
    query += [(k, v) for k, v in parse_qsl(parts.query) if k not in ("start", "pageSize")]
    return parts._replace(query=urlencode(query)).geturl()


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
    """A proxy dict, "direct" (no proxy at all), or None (Windows settings)."""
    if not PROXY_FILE.exists():
        return None
    line = PROXY_FILE.read_text(encoding="utf-8-sig").strip()
    if line.lower() == "direct":
        return "direct"
    return parse_proxy(line) if line else None


def set_proxy():
    print("\n  Paste USER:PASSWORD:HOST:PORT, or type one of these:")
    for word, meaning in (("check", "test the current connection"),
                          ("direct", "use no proxy at all"),
                          ("clear", "use the Windows proxy settings")):
        print(f"   {paint(word.ljust(7), 'gold')} {paint(meaning, 'dim')}")
    line = ask("\nProxy (Enter = no change): ").strip()
    word = line.lower()
    if not line:
        print("  Nothing changed.")
        return
    if word == "clear":
        PROXY_FILE.unlink(missing_ok=True)
        print(paint("  Cleared. The browser will use the Windows settings.", "green"))
        return
    if word == "direct":
        PROXY_FILE.write_text("direct", encoding="utf-8")
        print(paint("  Saved. The browser will connect without a proxy.", "green"))
    elif word != "check":
        server = parse_proxy(line)["server"]
        PROXY_FILE.write_text(line, encoding="utf-8")
        print(paint(f"  Saved. The browser will use {server}", "green"))
    check_connection()


# Signing in needs both: RocketReach's login waits for Google's reCAPTCHA.
CHECKS = [
    ("RocketReach", f"{BASE}/login"),
    ("RocketReach files", "https://static.rocketreach.co/images/logo/logo_on_white.svg"),
    ("Google reCAPTCHA", "https://www.google.com/recaptcha/api.js"),
    ("Google files", "https://www.gstatic.com/generate_204"),
]


def check_connection():
    proxy = load_proxy()
    if proxy is None:
        print(paint("  Cannot test the Windows settings from here. Paste a proxy "
                    "or type direct.", "yellow"))
        return
    print(paint("\n  Testing the connection...", "dim"))
    blocked = []
    with sync_playwright() as pw:
        web = pw.request.new_context(proxy=None if proxy == "direct" else proxy)
        for name, url in CHECKS:
            started = time.time()
            try:
                try:
                    status = web.get(url, timeout=15_000).status
                except PlaywrightError as e:
                    if "ECONNRESET" not in str(e):
                        raise
                    # One dropped connection is not a block: try again.
                    status = web.get(url, timeout=15_000, max_retries=3).status
                took = time.time() - started
                # RocketReach may refuse a non-browser request with 403, but
                # any answer from the site proves that the route works.
                good = status < 400 or (status == 403 and "RocketReach" in name)
                result = f"HTTP {status}, {took:.1f}s"
                color = ("green" if took < 5 else "yellow") if good else "red"
            except PlaywrightError as e:
                good, color = False, "red"
                result = "no answer in 15s" if "imeout" in str(e) else "blocked or refused"
                if "407" in str(e):
                    result = "proxy login rejected (407)"
            if not good:
                blocked.append(name)
            print(f"  {paint('●', color)} {name.ljust(18)} {paint(result, color)}")
        web.dispose()
    if blocked:
        print(paint(f"\n  Sign-in will probably hang: {', '.join(blocked)} did not work.\n"
                    "  Try another proxy, or type direct here.", "yellow"))
    else:
        print(paint("\n  Everything sign-in needs is reachable.", "green"))


def open_browser(pw, channel):
    PROFILE_DIR.mkdir(exist_ok=True)
    proxy = load_proxy()
    return pw.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        channel=channel,
        proxy=None if proxy == "direct" else proxy,
        args=["--no-proxy-server"] if proxy == "direct" else [],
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


def enter_pressed():
    if os.name != "nt":
        return False
    import msvcrt
    pressed = False
    while msvcrt.kbhit():
        pressed = msvcrt.getwch() in "\r\n" or pressed
    return pressed


def needed_for_login(url):
    host = urlparse(url).hostname or ""
    return host.endswith(("rocketreach.co", "gstatic.com")) or "/recaptcha/" in url


def wait_for_login(page, minutes=10):
    """Wait until the user has signed in, and say what is stuck if it hangs."""
    if not sys.stdin.isatty():
        return
    waiting, reported = {}, set()

    def report(url, problem):
        host = urlparse(url).hostname
        if host in reported:
            return
        reported.add(host)
        print(paint(f"  {host}: {problem}", "yellow"))
        if len(reported) == 1:
            print(paint("  Your proxy may be slow or blocking it. If sign-in hangs, close "
                        "the browser,\n  then use Proxy > check in the menu.", "dim"))

    def failed(request):
        waiting.pop(request, None)
        # Aborted requests are normal when a page changes.
        if needed_for_login(request.url) and "ABORTED" not in (request.failure or ""):
            report(request.url, f"failed ({request.failure})")

    def started(request):
        if needed_for_login(request.url):
            waiting[request] = time.time()

    def finished(request):
        waiting.pop(request, None)

    handlers = {"request": started, "requestfinished": finished, "requestfailed": failed}
    for event, handler in handlers.items():
        page.on(event, handler)
    print(f"\n  {paint('>', 'gold')} Sign in in the browser window. "
          "It continues by itself (or press Enter).")
    enter_pressed()  # drop keys typed earlier
    deadline = time.time() + minutes * 60
    try:
        while time.time() < deadline and not enter_pressed():
            page.wait_for_timeout(500)
            where = urlparse(page.url)
            if (where.hostname or "").endswith("rocketreach.co") and not (
                    where.path.startswith(("/login", "/signup", "/complete"))):
                try:
                    if page.evaluate(STATE_JS) not in ("login", "challenge"):
                        break
                except PlaywrightError:
                    if page.is_closed():
                        raise
                    # Otherwise the page was just changing: look again.
            for request, since in list(waiting.items()):
                if time.time() - since > 20:
                    report(request.url, "no answer after 20 seconds")
    finally:
        for event, handler in handlers.items():
            page.remove_listener(event, handler)


def do_login(ctx):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(f"{BASE}/login", wait_until="domcontentloaded")
    wait_for_login(page)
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


def write_csv(path, fields, rows):
    # utf-8-sig so Excel shows accented names correctly.
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: csv_cell(row.get(k, "")) for k in fields})


def save(rows, stem, company=None):
    OUTPUT_DIR.mkdir(exist_ok=True)
    data = {"company": company, "employees": rows} if company else rows
    (OUTPUT_DIR / f"{stem}.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    write_csv(OUTPUT_DIR / f"{stem}.csv", FIELDS, rows)
    if company:
        flat = {k: company[k] for k in ("name", "category", "website", "location",
                                        "employees", "revenue")}
        flat.update({f"info: {k}": v for k, v in company["info"].items()})
        flat["departments"] = [f"{d['name']} {d['share']}" for d in company["departments"]]
        flat["profile_url"] = company["profile_url"]
        flat["social_links"] = company["social_links"]
        write_csv(OUTPUT_DIR / f"{stem}_company.csv", list(flat), [flat])
    (OUTPUT_DIR / f"{stem}.html").write_text(
        build_report(rows, company), encoding="utf-8")


def csv_cell(value):
    text = "; ".join(value) if isinstance(value, list) else str(value)
    # Stop Excel from running scraped text (or "+1 555...") as a formula.
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


class ScrapeStop(Exception):
    """Stops a search with a message for the user. Saved pages are kept."""


def open_results(page, url, stem):
    """Load a results page. True if it has results, False if it is empty."""
    def load():
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        return page_state(page)

    state = load()
    if state == "challenge":
        ask("\nRocketReach wants a human check. Complete it in the "
            "browser, then press Enter here... ")
        state = page_state(page)
    if state == "login":
        print(paint("  You are not signed in.", "yellow"))
        wait_for_login(page)
        state = load()
    if state == "login":
        remember(signed_in=False)
        raise ScrapeStop("Not signed in to RocketReach. Sign in first.")
    if state not in ("results", "empty"):
        shot = OUTPUT_DIR / f"{stem}_problem.png"
        OUTPUT_DIR.mkdir(exist_ok=True)
        page.screenshot(path=str(shot))
        raise ScrapeStop(f"The page did not load ({state}). Screenshot: {shot}")
    remember(signed_in=True)
    page.wait_for_timeout(1500)  # let the cards finish rendering
    return state == "results"


def click_text(card, label):
    """Click the visible button with exactly this text. False if there is none."""
    button = card.get_by_text(label, exact=True).locator("visible=true").first
    if not button.count():
        return False
    try:
        button.click(timeout=1000)
    except PlaywrightTimeout:
        button.dispatch_event("click")  # something, like a banner, covers it
    return True


def wait_inside(card, selector, seconds):
    try:
        card.locator(selector).first.wait_for(state="attached", timeout=seconds * 1000)
        return True
    except PlaywrightTimeout:
        return False


# Work history and so on, or the "Other Emails" / "Other Phones" lists.
OPENED = 'ul.self-stretch, [data-onboarding-id^="other-"]'


def read_person(card):
    """Read a card, open it with View More, and read it again."""
    row = card.evaluate(EXTRACT_JS)
    if not row["name"]:
        return None
    has_more = click_text(card, "View More")
    row["complete"] = not has_more or wait_inside(card, OPENED, 5)
    if has_more and row["complete"]:
        opened = card.evaluate(EXTRACT_JS)
        for key, value in opened.items():
            if key in LIST_FIELDS:  # opening a card hides some contact chips
                row[key] = list(dict.fromkeys(row[key] + value))
            else:
                row[key] = row[key] or value
    return row


class Unlocker:
    """Clicks Get Contact Info, at most `limit` times. Every click may cost a credit.

    It goes at full speed until RocketReach greys the button out. Then it leaves the
    button alone, longer each time, and goes on slower than before.
    """

    BUTTON = '[data-onboarding-id="get-contact-button"] button'
    DONE = '[data-onboarding-id^="main-contact-info-lookup-complete"]'
    BUSY = '[data-onboarding-id^="main-contact-info-lookup-in-progress"]'
    WAITS = (60, 120, 300, 600, 1800, 3600)  # seconds; the last one repeats
    MAX_TRIES = 12  # about 8 hours
    MAX_FAILS = 3  # in a row

    def __init__(self, limit):
        self.left = limit
        self.unlocked = 0
        self.tries = 0  # while grey
        self.grey_since = 0
        self.burst = 0  # unlocks since the last grey button
        self.burst_start = time.time()
        self.refusal = None
        self.fails = 0
        self.pause = 0.7  # seconds between unlocks
        self.next_at = 0  # not before this time
        self.stopped = False  # gave up, as opposed to reaching the limit

    def unlock(self, page, card):
        """Returns "unlocked", "limited" (button is grey), "failed" or "" (nothing to do)."""
        button = card.locator(self.BUTTON).locator("visible=true").first
        if self.left < 1 or not button.count():  # no button: already unlocked
            return ""
        self.refusal = None
        if button.is_disabled():
            return "limited"
        gap = self.next_at - time.time()
        if gap > 0:
            if gap > 30:
                print(paint(f"        Next unlock at {clock(gap)}...", "dim"))
            page.wait_for_timeout(gap * 1000)
        try:
            button.click(timeout=5000)
        except PlaywrightTimeout:
            return "limited" if button.count() and button.is_disabled() else self.failed()
        started = time.time()
        while time.time() - started < 60:
            page.wait_for_timeout(150)
            if card.locator(self.DONE).count():
                page.wait_for_timeout(200)
                self.left -= 1
                self.unlocked += 1
                if self.tries:
                    print(paint("        Blue again after "
                                f"{minutes(time.time() - self.grey_since)}.", "green"))
                if self.tries or not self.burst:
                    self.burst, self.burst_start = 0, started
                self.burst += 1
                self.tries = self.fails = 0
                self.next_at = time.time() + self.pause * random.uniform(0.7, 1.4)
                return "unlocked"
            if not card.locator(self.BUSY).count():
                if button.count() and button.is_disabled():
                    return "limited"
                if time.time() - started > 8:
                    break
        self.left -= 1  # no answer: count it, it may have been charged
        return self.failed()

    def stop(self, why):
        self.left = 0
        self.stopped = True
        print(paint(f"        Unlocking stopped: {why}", "yellow"))

    def failed(self):
        self.fails += 1
        print(paint("        RocketReach did not unlock this contact, skipping it.", "yellow"))
        if self.fails >= self.MAX_FAILS:
            self.stop(f"{self.fails} failed in a row. Check the browser window.")
        return "failed"

    def note(self, response):
        """Remember RocketReach's refusal of a click; it may say what the limit is."""
        host = urlparse(response.url).hostname or ""
        refused = response.status == 429 or (
            response.status >= 400 and response.request.method == "POST")
        if refused and (host == "rocketreach.co" or host.endswith(".rocketreach.co")):
            self.refusal = response

    def refusal_text(self):
        """What RocketReach answered, and the seconds it asked to wait (0 = not said)."""
        if not self.refusal:
            return "", 0
        retry_after = self.refusal.headers.get("retry-after", "")
        try:
            body = " ".join(self.refusal.text().split())[:200]
        except PlaywrightError:
            body = ""
        said = f"HTTP {self.refusal.status}"
        if retry_after:
            said += f", wait {retry_after}s"
        return f"{said}  {body}".strip(), int(retry_after) if retry_after.isdigit() else 0

    def wait(self, page):
        """Wait before trying a grey button again. False once it is time to give up."""
        said, asked = self.refusal_text()
        if not self.tries:
            self.grey_since = time.time()
            self.pause = min(max(self.pause * 2, 10), 180)
            print(paint(f"        Get Contact Info went grey after {self.burst} unlocks in "
                        f"{minutes(time.time() - self.burst_start)}.", "yellow"))
            print(paint("        RocketReach says: " + said if said else
                        "        It was grey before the click, with no reason given.", "yellow"))
        if self.tries >= self.MAX_TRIES:
            self.stop(f"still grey after {minutes(time.time() - self.grey_since)}.")
            return False
        seconds = self.WAITS[min(self.tries, len(self.WAITS) - 1)]
        seconds = max(seconds, asked)  # never sooner than it asks for
        print(paint(f"        Leaving it alone until {clock(seconds)}. "
                    "(Ctrl+C stops; everything so far is saved.)", "dim"))
        self.tries += 1
        page.wait_for_timeout(seconds * 1000)
        return True


def clock(seconds):
    return time.strftime("%H:%M", time.localtime(time.time() + seconds))


def minutes(seconds):
    return f"{int(seconds)}s" if seconds < 60 else f"{seconds / 60:.0f} min"


def load_revealed():
    """Everyone saved with contact info and full details in earlier runs, by id."""
    people = {}
    for path in sorted(OUTPUT_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = data["employees"] if isinstance(data, dict) else data
            for row in rows:
                # Older files have no "complete" mark, so look for the opened details.
                complete = row.get("complete", bool(
                    row["jobs"] or row["education"] or row["skills"]))
                if complete and (row["emails"] or row["phones"]):
                    people[row["id"]] = {**{k: row[k] for k in FIELDS}, "complete": True}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # not one of our files, or an older format
    return people


def collect_people(page, url, pages, page_size, delay, stem, keyword, rows, company=None,
                   unlock=0):
    """Add everyone in a people search to rows. Saves after every page."""
    seen, unlocker, revealed = set(), Unlocker(unlock), load_revealed()
    page.on("response", unlocker.note)
    for page_no in range(1, pages + 1):
        page_url = at_page(url, page_no, page_size)
        if not open_results(page, page_url, stem):
            print(paint(f"  Page {page_no}: no more results.", "dim"))
            break
        total = "" if pages >= ALL_PAGES else f" of {pages}"
        print(paint(f"\n  Page {page_no}{total}", "gold"))
        before, copied, started = len(rows), 0, time.time()
        ids = page.locator("[data-profile-card-id]").evaluate_all(
            "cards => cards.map(c => c.getAttribute('data-profile-card-id'))")
        for person_id in ids:
            if person_id in seen:
                continue
            if person_id in revealed:
                seen.add(person_id)
                rows.append({**revealed[person_id], "keyword": keyword, "page": page_no})
                copied += 1
                continue
            card = page.locator(f'[data-profile-card-id="{person_id}"]').first
            result = unlocker.unlock(page, card)
            while result == "limited":
                save(rows, stem, company)
                if not unlocker.wait(page):
                    break  # result stays "limited"
                open_results(page, page_url, stem)  # a grey button stays grey until a reload
                result = unlocker.unlock(page, card)
            if result == "limited":
                break
            row = read_person(card) if card.count() else None
            if not row:
                continue
            seen.add(person_id)
            row.update(keyword=keyword, page=page_no)
            rows.append(row)
            print_contact(len(rows), row)
            if result == "unlocked":
                save(rows, stem, company)  # it was paid for: never lose it
            if unlocker.stopped:
                break
        if unlocker.stopped:  # contacts were asked for, so do not go on without them
            save(rows, stem, company)
            print(paint("  Run it again later to go on. People you already unlocked are "
                        "free.", "yellow"))
            break
        if len(rows) == before:
            print(paint("  Nothing new, stopping (end of results or your plan's "
                        "page limit).", "yellow"))
            break
        save(rows, stem, company)
        read = len(rows) - before - copied
        if copied:
            print(paint(f"  {copied} skipped: revealed before, copied from your earlier files",
                        "dim"))
        speed = f", {read / (time.time() - started) * 60:.0f} per minute" if read else ""
        print(paint(f"  {read} new contacts{speed} (total {len(rows)})", "dim"))
        if page_no < pages:
            gap = delay if read else 1
            page.wait_for_timeout((gap + random.uniform(0, gap / 2)) * 1000)
    if unlock:
        print(paint(f"\n  {unlocker.unlocked} contacts unlocked in this run.", "dim"))


def pick_company(cards, pick):
    found = [cards.nth(i).evaluate(COMPANY_JS) for i in range(cards.count())]
    print()
    for number, c in enumerate(found, 1):
        about = " · ".join(v for v in (c["website"], c["location"], c["employees"]) if v)
        print(f"  {paint(f'{number:>2}', 'gold')}  {c['name']}  {paint(about, 'dim')}")
    if not pick:
        answer = ask("\nWhich company? [1]: ").strip()
        pick = int(answer) if answer.isdigit() else 1
    if not 1 <= pick <= len(found):
        raise ScrapeStop(f"Choose a number from 1 to {len(found)}.")
    return cards.nth(pick - 1)


def read_company(card):
    """Open a company card and read all of it."""
    if not click_text(card, "View More") or not wait_inside(
            card, ".company-result-expandable__info-item", 15):
        print(paint("  Could not open the company, saving the short version.", "yellow"))
        return card.evaluate(COMPANY_JS)
    more = card.locator(".company-result-expandable__info-item button").filter(
        has_text=re.compile("more", re.I)).first
    if more.count():
        more.dispatch_event("click")  # full technology list
    # The right-hand side loads separately, and small companies have none.
    wait_inside(card, ".rr-dept-drilldown-pie-chart-content-legend-item", 8)
    return card.evaluate(COMPANY_JS)


def employees_search(page, card, company):
    """Click Search Employees and return the address of that search."""
    if click_text(card, "Search Employees"):
        try:
            page.wait_for_function(
                "() => location.pathname.startsWith('/person')", timeout=20_000)
            page.wait_for_timeout(1500)  # the address is completed a moment later
            return page.url
        except PlaywrightTimeout:
            pass
    if company["employees_url"]:
        return company["employees_url"]
    raise ScrapeStop("Could not open this company's employees.")


def ask_pages(default, page_size):
    answer = ask(f"How many pages ({page_size} people each, or all)? [{default}]: ").strip()
    try:
        return page_count(answer) if answer else default
    except (ValueError, argparse.ArgumentTypeError):
        fail("Pages must be a number or the word all.")


UNLOCK_ALL = 10**9  # everyone on the chosen pages


def unlock_count(value):
    value = value.strip().lower()
    if value != "all" and not value.isdigit():
        raise ValueError(value)
    return UNLOCK_ALL if value == "all" else int(value)


def ask_unlock():
    answer = ask("Unlock how many contacts (or all)? Each one uses your RocketReach "
                 "allowance [0]: ").strip()
    try:
        return unlock_count(answer or "0")
    except ValueError:
        fail("Give the number of contacts to unlock, 0, or the word all.")


def scrape_company(page, name, pick, pages, page_size, delay, stem, rows,
                   unlock=None):
    """Save a company, then its employees. pages=None asks once its size is known."""
    if not open_results(page, search_url("company", name, 10), stem):
        return
    card = pick_company(page.locator(COMPANY_CARD), pick)
    print(paint("\n  Opening the company...", "dim"))
    company = read_company(card)
    print_company(company)
    save(rows, stem, company)
    print(paint("  Company saved.", "green"))
    pages = pages or ask_pages(5, page_size)
    unlock = ask_unlock() if unlock is None else unlock
    url = employees_search(page, card, company)
    collect_people(page, url, pages, page_size, delay, stem, company["name"], rows, company,
                   unlock)


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


ALL_PAGES = 100_000


def page_count(value):
    return ALL_PAGES if value.strip().lower() == "all" else positive_int(value)


UPDATE_EXIT = 10  # tells run.bat to start update.bat


def draw_menu():
    status = load_status()
    try:
        proxy = load_proxy()
        if isinstance(proxy, dict):
            proxy_text = paint(proxy["server"].split("://")[1], "cyan")
        else:
            proxy_text = paint("none (direct)" if proxy else "none (Windows settings)", "dim")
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
    header("company in, employees out")
    print(f"  {paint('Proxy', 'dim')}     {proxy_text}")
    print(f"  {paint('Account', 'dim')}   {account}")
    print(f"  {paint('Last', 'dim')}      {paint(last, 'dim')}")
    if behind not in ("", "0"):
        print(f"  {paint('Update', 'dim')}    {paint('Update available: press 6', 'yellow')}")
    rule()
    section("SIGN IN")
    item("1", "RocketReach account", "opens a browser window")
    section("SCRAPE")
    item("2", "Company search", "company details + its employees")
    item("3", "People search", "by word")
    section("DATA & SETTINGS")
    item("4", "Open results folder")
    item("5", "Proxy", "set / check / direct / clear")
    item("6", "Update", "latest version from GitHub")
    print()
    item("0", "Exit")


def menu():
    screens = {"1": ["--login"], "2": ["--company", ""], "3": [], "5": ["--set-proxy"]}
    while True:
        draw_menu()
        try:
            choice = input(f"\n  {paint('>', 'gold')} Select [0-6]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice == "0":
            return 0
        if choice == "6":
            return UPDATE_EXIT
        if choice == "4":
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
    ap.add_argument("keyword", nargs="?", help="search people by word or phrase")
    ap.add_argument("--company", metavar="NAME",
                    help="search a company: saves its details and employees")
    ap.add_argument("--pick", type=positive_int,
                    help="which company in the results to use (asks if left out)")
    ap.add_argument("--login", action="store_true", help="sign in and save the session")
    ap.add_argument("--menu", action="store_true", help="show the menu")
    ap.add_argument("--set-proxy", action="store_true",
                    help="save a proxy for the browser (kept in proxy.txt)")
    ap.add_argument("--pages", type=page_count, metavar="N|all",
                    help="pages of people (asks if left out)")
    ap.add_argument("--unlock", type=unlock_count, metavar="N",
                    help="unlock up to N contacts, or all; uses your allowance (asks if left out)")
    ap.add_argument("--page-size", type=int, choices=(10, 25, 50), default=50,
                    help="people per page (default 50)")
    ap.add_argument("--delay", type=float, default=3,
                    help="seconds between pages, minimum 3 (default 3)")
    ap.add_argument("--channel", choices=["chrome", "msedge"],
                    help="use installed Chrome/Edge instead of Playwright's Chromium")
    args = ap.parse_args(argv)

    if args.menu:
        sys.exit(menu())

    if args.set_proxy:
        header("proxy for the scraper's browser")
        set_proxy()
        return

    if args.login:
        header("sign in to RocketReach")
    elif args.company is not None:
        header("company search")
    else:
        header("people search")

    by_company = args.company is not None
    keyword = ((args.company if by_company else args.keyword) or "").strip()
    pages, unlock = args.pages, args.unlock
    if not args.login and not keyword:
        keyword = ask("Company name: " if by_company else "Search word: ").strip()
        if not keyword:
            fail("Nothing to search for.")
        if not by_company and not pages:
            pages = ask_pages(3, args.page_size)
        if not by_company and unlock is None:
            unlock = ask_unlock()

    error, report, rows = None, None, []
    delay = max(args.delay, 3)
    with sync_playwright() as pw:
        ctx = open_browser(pw, args.channel)
        try:
            if args.login:
                do_login(ctx)
            if keyword:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                slug = re.sub(r"[^\w-]+", "_", keyword).strip("_") or "search"
                stem = f"{slug}_{time.strftime('%Y%m%d_%H%M%S')}"
                report = OUTPUT_DIR / f"{stem}.html"
                try:
                    if by_company:
                        scrape_company(page, keyword, args.pick, pages, args.page_size,
                                       delay, stem, rows, unlock)
                    else:
                        collect_people(page, search_url("person", keyword, args.page_size),
                                       pages or 3, args.page_size, delay, stem, keyword, rows,
                                       None, unlock or 0)
                except ScrapeStop as e:
                    error = str(e)
                if report.exists():
                    remember(last_keyword=keyword, last_count=len(rows),
                             last_time=time.strftime("%d %b %H:%M"))
                    print(paint(f"\n  Saved {len(rows)} contacts to {report}", "green"))
                    print(paint("  The CSV (Excel) and JSON files are next to it.", "dim"))
                elif not error:
                    print(paint("  Nothing found.", "yellow"))
        finally:
            ctx.close()

    if report and report.exists() and sys.stdin.isatty():
        if not ask("\nOpen the report now? [Y/n]: ").strip().lower().startswith("n"):
            os.startfile(report)
    if error:
        fail(error)


def guarded(argv=None):
    """main(), with expected problems shown as one plain line."""
    try:
        main(argv)
    except ValueError as e:
        fail(e)
    except PlaywrightTimeout:
        fail("RocketReach took too long to answer. Use Proxy > check in the menu.")
    except PlaywrightError as e:
        if "has been closed" in str(e):
            fail("The browser window was closed.")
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
