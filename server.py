#!/usr/bin/env python3
"""Serves the standings slideshow and a JSON API with the club's standings from nkbuitslagen.nl."""
import datetime
import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

CLUB = os.environ.get("KL_CLUB", "De Toekomst")
PORT = int(os.environ.get("KL_PORT", "8080"))
CACHE_SECONDS = int(os.environ.get("KL_CACHE_SECONDS", "600"))
BACKGROUND_URL = os.environ.get(
    "KL_BACKGROUND",
    "https://www.kvdetoekomst.nl/wp-content/uploads/2023/02/Voorpagina-KV-de-Toekomst-Clubhuis-1.jpg",
)
AJAX_URL = "https://nkbuitslagen.nl/wp-admin/admin-ajax.php"
PAGES = [
    ("Senioren", "https://nkbuitslagen.nl/standen-senioren/"),
    ("Junioren", "https://nkbuitslagen.nl/standen-junioren/"),
]
USER_AGENT = "Mozilla/5.0 (X11; Linux) klootschiet-standen"
LOGO_URL = os.environ.get(
    "KL_LOGO",
    "https://www.kvdetoekomst.nl/wp-content/uploads/2022/10/KV-de-Toekomst4kant.jpg",
)
NEWS_URL = os.environ.get(
    "KL_NEWS_URL",
    "https://www.kvdetoekomst.nl/wp-json/wp/v2/posts?per_page=3&_fields=date,title",
)
NEWS_MAX_DAYS = int(os.environ.get("KL_NEWS_DAYS", "90"))
HERE = os.path.dirname(os.path.abspath(__file__))
# Downloaded at runtime rather than committed: the images belong to the club, the repo is public.
IMAGES = {
    "/background": (BACKGROUND_URL, os.path.join(HERE, "cache", "background.img")),
    "/logo": (LOGO_URL, os.path.join(HERE, "cache", "logo.img")),
}
MONTHS = {m: i for i, m in enumerate(
    ["januari", "februari", "maart", "april", "mei", "juni", "juli",
     "augustus", "september", "oktober", "november", "december"], 1)}

TABLE_RE = re.compile(
    r'<p class="wp-block-paragraph">([^<]*)<div class="rcm-table rcm-states-table">'
    r'.*?name="action" value="([^"]*)"'
    r'.*?name="season" value="([^"]*)"'
    r'.*?name="competition" value="([^"]*)"',
    re.S,
)
NONCE_RE = re.compile(r'var rcm = \{.*?"nonce":"([a-f0-9]+)"')

_cache = {"time": 0.0, "data": None}
_news_cache = {"time": 0.0, "data": []}
_lock = threading.Lock()


def http(url, data=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8")


def parse_date(text):
    day, month, year = text.split()
    return datetime.date(int(year), MONTHS[month.lower()], int(day))


def fetch_program(nonce, season, competition):
    result = json.loads(http(AJAX_URL, {
        "action": "rcm_get_program_table",
        "nonce": nonce,
        "season": season,
        "competition": competition,
        "contest_date": "",
        "draw": 1,
        "start": 0,
        "length": 1000,
    }))
    matches = []
    for r in result.get("data", []):
        home_score, away_score = int(r[4] or 0), int(r[5] or 0)
        matches.append({
            "date": parse_date(r[1]),
            "home": html.unescape(str(r[2])),
            "away": html.unescape(str(r[3])),
            "home_score": home_score,
            "away_score": away_score,
            # Every match ends 3-0 or 2-1, so 0-0 means not played yet.
            "played": home_score + away_score > 0,
        })
    return matches


def add_movement(rows, matches):
    """Position change since the previous match day, by taking the last match day's results off the table."""
    played = [m for m in matches if m["played"]]
    if not played:
        return
    last_day = max(m["date"] for m in played)
    previous = {r["team"]: dict(r) for r in rows}
    for m in played:
        if m["date"] != last_day:
            continue
        for team, score in ((m["home"], m["home_score"]), (m["away"], m["away_score"])):
            if team not in previous:
                continue
            p = previous[team]
            p["points"] -= score
            key = {3: "w30", 2: "w21", 1: "l12", 0: "l03"}[score]
            p[key] -= 1
    # The site's tie-break rules are unknown; the current order breaks remaining ties.
    ranked = sorted(previous.values(), key=lambda r: (-r["points"], -r["w30"], -r["w21"], r["pos"]))
    previous_pos = {r["team"]: i for i, r in enumerate(ranked, 1)}
    for r in rows:
        r["move"] = previous_pos[r["team"]] - r["pos"]


def describe(match, team):
    home = match["home"] == team
    result = {
        "date": match["date"].isoformat(),
        "home": home,
        "opponent": match["away"] if home else match["home"],
    }
    if match["played"]:
        result["score"] = [match["home_score"], match["away_score"]] if home else [match["away_score"], match["home_score"]]
    return result


def club_matches(rows, matches):
    today = datetime.date.today()
    result = []
    for team in (r["team"] for r in rows if r["club"]):
        own = [m for m in matches if team in (m["home"], m["away"])]
        played = [m for m in own if m["played"]]
        upcoming = [m for m in own if not m["played"] and m["date"] >= today]
        result.append({
            "team": team,
            "last": describe(max(played, key=lambda m: m["date"]), team) if played else None,
            "next": describe(min(upcoming, key=lambda m: m["date"]), team) if upcoming else None,
        })
    return result


def fetch_group(group, url):
    page = http(url)
    nonce_match = NONCE_RE.search(page)
    if not nonce_match:
        raise RuntimeError(f"Geen nonce gevonden op {url}")
    nonce = nonce_match.group(1)

    classes = []
    for title, action, season, competition in TABLE_RE.findall(page):
        result = json.loads(http(AJAX_URL, {
            "action": action,
            "nonce": nonce,
            "season": season,
            "competition": competition,
            "draw": 1,
            "start": 0,
            "length": 100,
        }))
        rows = [
            {
                "pos": r[0], "team": html.unescape(str(r[1])), "played": r[2], "points": r[3],
                "w30": r[4], "w21": r[5], "l12": r[6], "l03": r[7],
                "club": html.unescape(str(r[1])).lower().startswith(CLUB.lower()),
            }
            for r in result.get("data", [])
        ]
        if any(r["club"] for r in rows):
            title = html.unescape(title.strip())
            matches = []
            try:
                matches = fetch_program(nonce, season, competition)
                add_movement(rows, matches)
            except Exception as e:
                print(f"Programma {title} niet opgehaald: {e}", flush=True)
            classes.append({
                "group": group,
                "title": title,
                "season": season,
                "rows": rows,
                "matches": club_matches(rows, matches),
            })
    return classes


def get_standings():
    with _lock:
        if _cache["data"] and time.time() - _cache["time"] < CACHE_SECONDS:
            return _cache["data"]
        try:
            classes = []
            for group, url in PAGES:
                classes.extend(fetch_group(group, url))
            _cache["data"] = {"club": CLUB, "updated": time.strftime("%d-%m-%Y %H:%M"), "classes": classes}
            _cache["time"] = time.time()
        except Exception as e:
            # Keep showing the last good standings when the site is briefly unreachable.
            if not _cache["data"]:
                raise
            print(f"Ophalen mislukt, oude standen blijven staan: {e}", flush=True)
            _cache["time"] = time.time() - CACHE_SECONDS + 60
        return _cache["data"]


def get_news():
    """Recent news titles from the club site; old news is left out so the banner never looks stale."""
    with _lock:
        if time.time() - _news_cache["time"] < CACHE_SECONDS or not NEWS_URL:
            return _news_cache["data"]
        try:
            posts = json.loads(http(NEWS_URL))
            cutoff = time.time() - NEWS_MAX_DAYS * 86400
            _news_cache["data"] = [
                html.unescape(p["title"]["rendered"]).strip()
                for p in posts
                if time.mktime(time.strptime(p["date"][:19], "%Y-%m-%dT%H:%M:%S")) >= cutoff
            ]
        except Exception as e:
            print(f"Nieuws ophalen mislukt: {e}", flush=True)
        _news_cache["time"] = time.time()
        return _news_cache["data"]


def get_image(path):
    url, file = IMAGES[path]
    with _lock:
        if not os.path.exists(file) and url:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
            os.makedirs(os.path.dirname(file), exist_ok=True)
            with open(file + ".tmp", "wb") as f:
                f.write(data)
            os.replace(file + ".tmp", file)
        with open(file, "rb") as f:
            return f.read()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=os.path.join(HERE, "web"), **kwargs)

    def do_GET(self):
        if self.path.startswith("/api/standings"):
            try:
                body = json.dumps(get_standings()).encode()
                self.send_response(200)
            except Exception as e:
                body = json.dumps({"error": str(e)}).encode()
                self.send_response(502)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/api/news"):
            body = json.dumps(get_news()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        path = self.path.split("?")[0]
        if path in IMAGES:
            try:
                body = get_image(path)
            except Exception as e:
                print(f"Afbeelding {path} niet beschikbaar: {e}", flush=True)
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    print(f"Diashow voor '{CLUB}' op http://localhost:{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
