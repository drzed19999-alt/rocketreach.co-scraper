"""Builds the HTML report: one self-contained page, no internet needed."""

import time
from html import escape
from urllib.parse import urlparse

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>@TITLE@</title>
<style>
:root { --gold:#f2b705; --bg:#0d0d0d; --panel:#161616; --line:#2b2b2b; --text:#eee; --dim:#9a9a9a; --green:#4ade80; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.45 "Segoe UI",system-ui,sans-serif; }
main { max-width:1280px; margin:0 auto; padding:28px 20px 60px; }
header { border-top:2px solid var(--gold); border-bottom:2px solid var(--gold); padding:16px 0; }
.brand { font-family:Consolas,monospace; color:var(--dim); }
.brand b { color:#fff; letter-spacing:.06em; margin:0 8px; }
.brand i { color:var(--gold); font-style:normal; font-weight:700; }
h1 { margin:8px 0 2px; font-size:28px; overflow-wrap:anywhere; }
.when { color:var(--dim); }
.tools { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin:20px 0 14px; }
#find { flex:1 1 260px; padding:10px 14px; border:1px solid var(--line); border-radius:8px; background:var(--panel); color:var(--text); font:inherit; }
button { font:inherit; cursor:pointer; color:inherit; background:none; border:0; }
.chip { padding:9px 14px; border:1px solid var(--line); border-radius:8px; background:var(--panel); }
.chip[aria-pressed=true] { background:var(--gold); border-color:var(--gold); color:#111; font-weight:600; }
:focus-visible { outline:2px solid var(--gold); outline-offset:2px; }
#shown { color:var(--dim); margin-left:auto; }
table { width:100%; border-collapse:collapse; background:var(--panel); }
th { position:sticky; top:0; background:#1f1f1f; text-align:left; border-bottom:1px solid var(--gold); padding:0; }
th button, th span { display:block; width:100%; padding:11px 12px; text-align:left; font-size:13px; font-weight:600; color:var(--dim); }
th button:hover { color:var(--gold); }
th[aria-sort=ascending] button::after { content:" \\2191"; color:var(--gold); }
th[aria-sort=descending] button::after { content:" \\2193"; color:var(--gold); }
td { padding:12px; border-bottom:1px solid var(--line); vertical-align:top; overflow-wrap:break-word; }
tbody tr:hover { background:#1c1c1c; }
.num { color:var(--gold); font-family:Consolas,monospace; }
.name { font-weight:600; }
.dim { color:var(--dim); }
a { color:var(--gold); }
td a { display:inline-block; margin-right:10px; white-space:nowrap; }
.info a, .info div { display:block; margin:0; }
.info a { color:var(--green); }
details { margin-top:6px; font-weight:400; }
summary { cursor:pointer; color:var(--gold); font-size:13px; }
details h4 { margin:10px 0 2px; font-size:12px; color:var(--dim); }
details ul { margin:0; padding-left:18px; }
.company { margin:20px 0 28px; }
.company dl { display:grid; grid-template-columns:130px minmax(0,1fr); gap:8px 16px; margin:0; }
.company dt { color:var(--dim); }
.company dd { margin:0; overflow-wrap:anywhere; }
.company h2, h2.people { font-size:18px; margin:26px 0 10px; }
.bar { display:grid; grid-template-columns:180px minmax(0,1fr) 48px; gap:12px; align-items:center; margin:6px 0; max-width:640px; }
.bar i { display:block; height:10px; background:var(--gold); min-width:2px; }
.bar b { font-weight:400; text-align:right; }
.company details { margin-top:14px; }
.company summary { font-size:15px; padding:4px 0; }
.company details dl { margin-top:10px; }
#none { padding:40px; text-align:center; color:var(--dim); background:var(--panel); }
@media (max-width:900px) {
  thead { display:none; }
  table, tbody, tr, td { display:block; }
  tr { padding:12px 4px; border-bottom:1px solid var(--line); }
  td { border:0; padding:3px 12px; overflow-wrap:anywhere; }
  td a { white-space:normal; }
  td:empty { display:none; }
  .company dl { grid-template-columns:minmax(0,1fr); gap:2px; }
  .company dd { margin-bottom:8px; }
  .bar { grid-template-columns:120px minmax(0,1fr) 44px; }
}
@media print {
  :root { --bg:#fff; --panel:#fff; --text:#000; --dim:#555; --line:#ccc; --green:#000; }
  .tools { display:none; } .brand b { color:#000; } th { position:static; background:#fff; } a { color:#000; }
}
</style>
</head>
<body>
<main>
<header>
  <div class="brand"><i>$</i> <b>OUTLAWS</b> &middot; RocketReach</div>
  <h1>@KEYWORD@</h1>
  <div class="when">@SUMMARY@</div>
</header>
@COMPANY@
<div class="tools">
  <input id="find" type="search" placeholder="Filter by name, title, company, place..." aria-label="Filter contacts">
  <button class="chip" data-need="email" aria-pressed="false">Has email (@EMAILS@)</button>
  <button class="chip" data-need="phone" aria-pressed="false">Has phone (@PHONES@)</button>
  <span id="shown" aria-live="polite"></span>
</div>
<table id="people">
<thead><tr>
  <th><button>#</button></th><th><button>Name</button></th><th><button>Title</button></th>
  <th><button>Company</button></th><th><button>Location</button></th>
  <th><span>Email / phone</span></th><th><span>Links</span></th>
</tr></thead>
<tbody>
@ROWS@
</tbody>
</table>
<div id="none" hidden>No contacts match this filter.</div>
</main>
<script>
const body = document.querySelector('#people tbody'), rows = [...body.rows];
const find = document.getElementById('find'), chips = [...document.querySelectorAll('.chip')];
function update() {
  const words = find.value.toLowerCase().split(/\\s+/).filter(Boolean);
  const need = chips.filter(c => c.getAttribute('aria-pressed') === 'true').map(c => c.dataset.need);
  let count = 0;
  for (const r of rows) {
    const text = r.textContent.toLowerCase();
    const ok = words.every(w => text.includes(w)) && need.every(n => n in r.dataset);
    r.hidden = !ok; r.style.display = ok ? '' : 'none'; count += ok;
  }
  document.getElementById('shown').textContent = count + ' of ' + rows.length + ' shown';
  document.getElementById('none').hidden = count > 0;
}
find.addEventListener('input', update);
chips.forEach(c => c.addEventListener('click', () => {
  c.setAttribute('aria-pressed', c.getAttribute('aria-pressed') !== 'true'); update();
}));
document.querySelectorAll('th').forEach((th, i) => th.querySelector('button')?.addEventListener('click', () => {
  const up = th.getAttribute('aria-sort') !== 'ascending';
  document.querySelectorAll('th').forEach(t => t.removeAttribute('aria-sort'));
  th.setAttribute('aria-sort', up ? 'ascending' : 'descending');
  const key = r => (r.cells[i].dataset.sort ?? r.cells[i].textContent).trim();
  rows.sort((a, b) => {
    const x = key(a), y = key(b);
    if (!x || !y) return !x - !y;  // empty cells always go last
    return x.localeCompare(y, undefined, {numeric: true, sensitivity: 'base'}) * (up ? 1 : -1);
  });
  body.append(...rows);
}));
update();
</script>
</body>
</html>
"""


def link(url, label, web=True):
    # Scraped text is never trusted: only plain web links become clickable.
    if web and not url.startswith(("https://", "http://")):
        return ""
    extra = ' target="_blank" rel="noopener noreferrer"' if web else ""
    return f'<a href="{escape(url)}"{extra}>{escape(label)}</a>'


def site_name(url):
    host = (urlparse(url).hostname or "link").lower()
    parts = host.split(".")
    name = parts[-2] if len(parts) > 1 else host
    return {"linkedin": "LinkedIn", "github": "GitHub", "youtube": "YouTube"}.get(
        name, name.capitalize())


def contact_info(r):
    out = [link(f"mailto:{e}", e, web=False) for e in r["emails"]]
    out += [link("tel:" + "".join(c for c in p if c in "+0123456789"), p, web=False)
            for p in r["phones"]]
    if not out:
        hints = r["email_teaser"] + r["phone_teaser"]
        out = [f'<div class="dim">{escape(h)} (locked)</div>' for h in hints]
    return "".join(out)


def details(r):
    blocks = [("Experience", r["jobs"]), ("Education", r["education"]),
              ("Skills", [", ".join(r["skills"])] if r["skills"] else []),
              ("Credentials", r["credentials"])]
    body = "".join(f"<h4>{name}</h4><ul>{''.join(f'<li>{escape(v)}</li>' for v in values)}</ul>"
                   for name, values in blocks if values)
    return f"<details><summary>Full profile</summary>{body}</details>" if body else ""


def company_panel(c):
    if not c:
        return ""
    facts = {"Category": c["category"], "Website": c["website"], "Location": c["location"],
             "Employees": c["employees"], "Revenue": c["revenue"], **c["info"]}
    shown = ("Category", "Website", "Location", "Employees", "Revenue")

    def line(k):
        return f"<dt>{escape(k)}</dt><dd>{escape(facts[k])}</dd>" if facts[k] else ""

    top = "".join(line(k) for k in shown)
    lines = [line(k) for k in facts if k not in shown]
    links = link(c["profile_url"], "RocketReach") + " "
    links += " ".join(link(u, site_name(u)) for u in c["social_links"])
    if links.strip():
        lines.append(f"<dt>Links</dt><dd>{links}</dd>")
    out = f'<dl>{"".join(lines)}</dl>' if any(lines) else ""
    if c["departments"]:
        out += "<h2>Departments</h2>"
        for d in c["departments"]:
            number = "".join(ch for ch in d["share"] if ch.isdigit()) or "0"
            out += (f'<div class="bar"><span>{escape(d["name"])}</span>'
                    f'<span><i style="width:{min(int(number), 100)}%"></i></span>'
                    f'<b>{escape(d["share"])}</b></div>')
    more = f"<details><summary>More company details</summary>{out}</details>" if out else ""
    return (f'<section class="company"><dl>{top}</dl>{more}</section>'
            '<h2 class="people">Employees</h2>')


def table_row(number, r):
    title = escape(r["title"])
    if not title and r["past_title"]:
        title = f'{escape(r["past_title"])} <span class="dim">(past)</span>'
    links = link(r["profile_url"], "RocketReach")
    links += "".join(link(u, site_name(u)) for u in r["social_links"])
    flags = (" data-email" if r["emails"] else "") + (" data-phone" if r["phones"] else "")
    return (f'<tr{flags}><td class="num">{number}</td><td class="name" data-sort="{escape(r["name"])}">{escape(r["name"])}{details(r)}</td>'
            f'<td>{title}</td><td>{escape(r["company"])}</td><td>{escape(r["location"])}</td>'
            f'<td class="info">{contact_info(r)}</td><td>{links}</td></tr>')


def build_report(rows, company=None):
    keyword = company["name"] if company else rows[0]["keyword"] if rows else ""
    values = {
        "TITLE": escape(f"{keyword} - OUTLAWS RocketReach"),
        "KEYWORD": escape(keyword),
        "SUMMARY": f"{len(rows)} contacts, saved {time.strftime('%d %B %Y, %H:%M')}",
        "EMAILS": str(sum(bool(r["emails"]) for r in rows)),
        "PHONES": str(sum(bool(r["phones"]) for r in rows)),
    }
    page = PAGE
    for name, value in values.items():
        page = page.replace(f"@{name}@", value.replace("@", "&#64;"))
    # Rows go in last, so nothing scraped can be mistaken for a placeholder.
    before, after = page.split("@ROWS@")
    before = before.replace("@COMPANY@", company_panel(company))
    return before + "\n".join(table_row(i, r) for i, r in enumerate(rows, 1)) + after
