"""Circle cards on /leadership-institute-registration/, driven by data/circles.json.

The same file lives in ATHENA-International/website-uat and ATHENA-International/website.

  python tools/circles.py render              rebuild the #circles section from data/circles.json
  python tools/circles.py apply FILE...       apply request files (add / remove / publish), then render
  python tools/circles.py migrate             one-off: read the current cards from the page into data/circles.json

A Circle is on sale only until it starts: cards whose "start" has passed are left out of the HTML, and a small
script removes them in the browser at the exact minute, so an open page never sells a Circle that already began.
"""
from __future__ import annotations
import datetime as dt
import html
import io
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "circles.json"
PAGE = ROOT / "leadership-institute-registration" / "index.html"
PHOTOS = ROOT / "assets" / "circles"
UAT_RAW = "https://raw.githubusercontent.com/ATHENA-International/website-uat/main/"
SECTION_RE = re.compile(r'<section class="sec sand cp" id="circles">.*?</section>', re.S)
UA = {"User-Agent": "ATHENA-Circles-Robot/1.0"}

EMPTY = ('<p class="cempty tc"{hidden}>New ATHENA Leadership Circles are coming soon. '
         '<a href="mailto:coordinator@athenainternational.org?subject=Notify%20me%20about%20new%20ATHENA%20Leadership%20Circles">'
         "Ask to be notified</a></p>")
EXPIRE_JS = ('<script>(function(){var s=document.getElementById("circles");if(!s)return;var n=Date.now(),k=0;'
             's.querySelectorAll(".ccard[data-start]").forEach(function(a){if(Date.parse(a.getAttribute("data-start"))<=n)a.remove();else k++});'
             'if(!k){var e=s.querySelector(".cempty");if(e)e.hidden=false}})();</script>')


def load() -> list[dict]:
    return json.loads(DATA.read_text()) if DATA.exists() else []


def save(circles: list[dict]) -> None:
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(sorted(circles, key=lambda c: c["start"]), indent=2, ensure_ascii=False) + "\n")


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def on_sale(c: dict, at: dt.datetime) -> bool:
    return c.get("status", "active") == "active" and dt.datetime.fromisoformat(c["start"]) > at


# ---------- HTML ----------

def card(c: dict) -> str:
    p = c["photo"]  # path without size suffix, relative to the site root, e.g. assets/circles/norcal-20270106
    img = (f'<img src="../{p}-288.webp" srcset="../{p}-144.webp 144w, ../{p}-288.webp 288w" sizes="72px" width="288" height="288" '
           f'alt="{c["who"]}, facilitator" loading="lazy" decoding="async">') if p else ""
    creds = ('<ul class="checks">' + "".join(f"<li>{x}</li>" for x in c.get("creds", [])) + "</ul>") if c.get("creds") else ""
    more = ((f'<p class="lede serif">{c["intro"]}</p>' if c.get("intro") else "") + "".join(f"<p>{x}</p>" for x in c.get("body", []))
            + (f'<p class="callout">{c["call"]}</p>' if c.get("call") else "")
            + (f'<h4>{c["about_title"]}</h4><p>{c["about"]}</p>' if c.get("about") else "") + creds)
    details = f'<details class="cmore"><summary>About this Circle</summary><div>{more}</div></details>' if more else ""
    return (f'<article class="ccard" data-start="{c["start"]}"><div class="ccard-who">{img}<div><p class="kicker">Facilitated by</p>'
            f'<p class="who">{c["who"]}</p></div></div>'
            f'<h3>{c["day"]}<span>{c["dates"]}</span></h3><ul class="cfacts"><li>{c["times"]}</li><li>{c.get("sessions", 10)} live sessions</li>'
            f'<li>Virtual via Zoom</li></ul>'
            f'<p class="buy"><span class="price">{c["price"]}</span><a class="btn" href="{html.escape(c["buy_url"], quote=True)}" rel="noopener" '
            f'data-buy="{c["id"]}">Register for this Circle</a></p>{details}</article>')


def section(circles: list[dict], at: dt.datetime) -> str:
    live = sorted((c for c in circles if on_sale(c, at)), key=lambda c: c["start"])
    return ('<section class="sec sand cp" id="circles"><div class="wrap"><h2 class="h-sec tc">Upcoming ATHENA <em>Leadership Circles</em></h2>'
            f'<div class="grid g3 top ccards">{"".join(card(c) for c in live)}</div>'
            f'{EMPTY.format(hidden="" if not live else " hidden")}{EXPIRE_JS}</div></section>')


def render(at: dt.datetime | None = None) -> bool:
    s = PAGE.read_text()
    new = SECTION_RE.sub(lambda m: section(load(), at or now()), s, count=1)
    if new == s:
        return False
    PAGE.write_text(new)
    return True


# ---------- photos ----------

def save_photo(src: str, base: str) -> str:
    """Facilitator photo (Google Drive link or https URL) -> assets/circles/<base>-144.webp and -288.webp. Returns the path base."""
    from PIL import Image, ImageOps
    m = re.search(r"/d/([\w-]+)|[?&]id=([\w-]+)", src)
    url = f"https://drive.google.com/uc?export=download&id={m.group(1) or m.group(2)}" if "drive.google" in src and m else src
    raw = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    w, h = im.size
    side = min(w, h)
    top = int((h - side) * 0.2) if h > w else 0  # portrait: keep the face in the upper part
    im = im.crop(((w - side) // 2, top, (w - side) // 2 + side, top + side))
    PHOTOS.mkdir(parents=True, exist_ok=True)
    for px in (144, 288):
        im.resize((px, px), Image.LANCZOS).save(PHOTOS / f"{base}-{px}.webp", quality=82, method=6)
    return f"assets/circles/{base}"


# ---------- a new card from plain answers ----------

def _parse_time(t: str) -> tuple[dt.time, dt.time]:
    """'1:00 - 3:00 p.m. PT' (any dash or 'to') -> (13:00, 15:00). One am/pm marker applies to both ends."""
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*([ap])?\.?m?\.?\s*(?:-|–|—|to)\s*(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?", t, re.I)
    if not m:
        raise ValueError(f"Cannot read the time {t!r}")
    h1, m1, a1, h2, m2, a2 = m.groups()
    a1 = (a1 or a2).lower()
    to24 = lambda h, mi, a: dt.time(int(h) % 12 + (12 if a.lower() == "p" else 0), int(mi or 0))
    s, e = to24(h1, m1, a1), to24(h2, m2, a2)
    if s >= e and a1 == "p":
        s = to24(h1, m1, "a")
    return s, e


def _clock(t: dt.time) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d}"


def _span(s: dt.time, e: dt.time, zone: str) -> str:
    ap = lambda t: "a.m." if t.hour < 12 else "p.m."
    if ap(s) == ap(e):
        return f"{_clock(s)} to {_clock(e)} {ap(e)} {zone}"
    return f"{_clock(s)} {ap(s)} to {_clock(e)} {ap(e)} {zone}"


def from_plain(p: dict) -> dict:
    """Plain answers (no HTML) -> card data. Text is escaped here, so answers can contain &, < or quotes safely."""
    from zoneinfo import ZoneInfo
    esc = lambda s: html.escape((s or "").strip(), quote=False)
    sd, ed = dt.date.fromisoformat(p["start_date"]), dt.date.fromisoformat(p["end_date"])
    t1, t2 = _parse_time(p["time_pt"])
    start = dt.datetime.combine(sd, t1, tzinfo=ZoneInfo("America/Los_Angeles"))
    plus3 = lambda t: (dt.datetime.combine(sd, t) + dt.timedelta(hours=3)).time()
    who = esc(p["facilitator"])
    first = re.sub(r"^(Dr\.|Dr)\s+", "", p["facilitator"].strip()).split()[0]
    paras = [x for x in re.split(r"\n\s*\n", (p.get("invitation") or "").strip()) if x.strip()]
    intro = (p.get("intro") or "").strip()
    if intro and not intro.startswith(("“", '"')):
        intro = f"“{intro}”"
    return {
        "id": p["id"], "start": start.isoformat(), "status": "active", "source": "robot",
        "who": who, "day": esc(p["day_of_week"]),
        "dates": f"{sd:%b} {sd.day} to {ed:%b} {ed.day}, {ed.year}",
        "times": f"{_span(t1, t2, 'PT')} · {_span(plus3(t1), plus3(t2), 'ET')}",
        "sessions": int(p.get("sessions") or 10), "price": esc(p["price"]), "buy_url": p["zeffy_url"].strip(),
        "intro": esc(intro).replace("&quot;", '"'), "body": [esc(x).replace("\n", " ") for x in paras],
        "call": esc(p.get("closing")), "about_title": f"About {esc(first)}" if p.get("bio") else "", "about": esc(p.get("bio")),
        "creds": [esc(x) for x in (p.get("credentials") or []) if x and x.strip()][:3],
        "photo_url": p.get("photo_url", ""),
    }


# ---------- requests ----------

def apply(req: dict) -> dict:
    circles = load()
    action = req["action"]
    if action == "add":
        c = from_plain(req["circle"]) if "start_date" in req["circle"] else dict(req["circle"])
        photo_src = c.pop("photo_url", "")
        c["photo"] = save_photo(photo_src, c["id"]) if photo_src else ""
        c.setdefault("status", "active")
        circles = [x for x in circles if x["id"] != c["id"]] + [c]
        save(circles)
        return {"status": "ok", "action": "add", "id": c["id"]}
    if action == "remove":
        ids = {x["id"] for x in circles}
        if req["id"] not in ids:
            return {"status": "error", "action": "remove", "error": f"No Circle with id {req['id']} on this page"}
        for x in circles:
            if x["id"] == req["id"]:
                x["status"] = "removed"
        save(circles)
        return {"status": "ok", "action": "remove", "id": req["id"]}
    if action == "publish":  # production only: copy ONE approved Circle (its card or its removal) from UAT
        uat = json.loads(urllib.request.urlopen(urllib.request.Request(UAT_RAW + "data/circles.json", headers=UA), timeout=60).read())
        wanted = [c for c in uat if c["id"] == req.get("id")] if req.get("id") else uat
        if not wanted:
            return {"status": "error", "action": "publish", "error": f"No Circle with id {req.get('id')} on the test page"}
        for c in wanted:
            if c.get("status", "active") == "active" and c.get("photo", "").startswith("assets/circles/"):
                for px in (144, 288):
                    rel = f'{c["photo"]}-{px}.webp'
                    dest = ROOT / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(urllib.request.urlopen(urllib.request.Request(UAT_RAW + rel, headers=UA), timeout=60).read())
            circles = [x for x in circles if x["id"] != c["id"]] + [c]
        save(circles)
        return {"status": "ok", "action": "publish", "id": req.get("id") or "all", "circles": len(wanted)}
    return {"status": "error", "error": f"Unknown action {action!r}"}


def post(url: str, payload: dict) -> None:
    data = json.dumps(payload).encode()
    urllib.request.urlopen(urllib.request.Request(url, data=data, headers={**UA, "Content-Type": "application/json"}), timeout=30)


# ---------- one-off migration from the Squarespace-era cards ----------

START_PT = {"norca-jan27-athena-leadership-circle": "2027-01-06T15:00:00-08:00",
            "positively-powered-virtual-fall26": "2027-01-20T10:30:00-08:00",
            "rathbun-pr-0926-athena-leadership-circle": "2027-02-02T14:30:00-08:00"}


def migrate() -> None:
    sec = SECTION_RE.search(PAGE.read_text()).group(0)
    out = []
    for a in re.findall(r'<article class="ccard">(.*?)</article>', sec, re.S):
        g = lambda rx: (re.search(rx, a, re.S).group(1) if re.search(rx, a, re.S) else "")
        cid = g(r'data-buy="([^"]+)"')
        more = g(r'<details class="cmore"><summary>About this Circle</summary><div>(.*)</div></details>')
        out.append({
            "id": cid, "start": START_PT[cid], "status": "active", "source": "squarespace",
            "who": g(r'class="who">([^<]+)'), "photo": g(r'src="\.\./(assets/img/[0-9a-f]+)-288\.webp"'),
            "day": g(r"<h3>(.*?)<span>"), "dates": g(r"<span>(.*?)</span></h3>"), "times": g(r'<ul class="cfacts"><li>(.*?)</li>'),
            "sessions": 10, "price": g(r'class="price">([^<]+)'), "buy_url": html.unescape(g(r'class="btn" href="([^"]+)"')),
            "intro": g(r'<p class="lede serif">(.*?)</p>'),
            "body": [x for x in re.findall(r"(?<!</h4>)<p>(.*?)</p>", more.split("<h4>")[0])],
            "call": g(r'<p class="callout">(.*?)</p>'),
            "about_title": g(r"<h4>(.*?)</h4>"), "about": g(r"</h4><p>(.*?)</p>"),
            "creds": re.findall(r"<li>(.*?)</li>", g(r'<ul class="checks">(.*?)</ul>')),
        })
    save(out)
    print(f"migrated {len(out)} circles")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "render"
    if cmd == "migrate":
        migrate()
    elif cmd == "render":
        print("changed" if render() else "unchanged")
    elif cmd == "apply":
        results = []
        for f in sys.argv[2:]:
            req = json.loads(Path(f).read_text())
            try:
                r = apply(req)
            except Exception as e:  # report to the robot, then fail the job
                r = {"status": "error", "action": req.get("action"), "error": f"{type(e).__name__}: {e}"}
            render()
            results.append((req, r))
        print(json.dumps([r for _, r in results], indent=2))
        if any(r["status"] != "ok" for _, r in results):
            for req, r in results:
                if req.get("callback_url"):
                    post(req["callback_url"], r)
            sys.exit(1)
        # callbacks for successful requests are sent by the workflow after the commit is pushed
        Path("/tmp/circles-results.json").write_text(json.dumps([{"callback_url": q.get("callback_url"), **r} for q, r in results]))
