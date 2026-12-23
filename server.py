#!/usr/bin/env python3
"""Serves the standings slideshow and a JSON API with the club's standings from nkbuitslagen.nl."""
import datetime
import glob
import hashlib
import html
import json
import os
import re
import subprocess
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
CACHE_DIR = os.path.join(HERE, "cache")
IMAGE_RETRY_SECONDS = 300
QUICK_RETRIES = 5
STALE_SECONDS = 3 * 3600
KEEP_VANISHED_SECONDS = 7 * 86400
# The page asks for the version every minute.
PAGE_SILENT_SECONDS = 300
# Downloaded at runtime rather than committed: the images belong to the club, the repo is public.
IMAGES = {"/background": ("background", BACKGROUND_URL), "/logo": ("logo", LOGO_URL)}
IMAGE_TYPES = [
    (b"\x89PNG", "image/png"),
    (b"\xff\xd8", "image/jpeg"),
    (b"GIF8", "image/gif"),
    (b"RIFF", "image/webp"),
]


def git(*args):
    return subprocess.run(["git", "-C", HERE, *args], capture_output=True, text=True, check=True).stdout.strip()


def code_version():
    """Changes with every update, so open pages know to reload."""
    try:
        return git("rev-parse", "HEAD")
    except Exception:
        return str(time.time())


def version_label():
    """X.Y from the latest vX.Y tag, plus 0.1 for every change merged into main since then."""
    try:
        described = git("describe", "--tags", "--long", "--first-parent", "--match", "v[0-9]*")
        major, minor, merged = re.fullmatch(r"v(\d+)\.(\d+)-(\d+)-g[0-9a-f]+", described).groups()
        return f"{major}.{int(minor) + int(merged)}"
    except Exception:
        return ""


VERSION = code_version()
VERSION_LABEL = version_label()
MOVEMENT_RESET = datetime.time(9, 0)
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

_standings = None
# Monotonic, because a Pi has no clock battery: after a reboot without internet the date is wrong.
_refreshed_at = None
_first_fetch_done = threading.Event()
_page_seen_at = time.monotonic()
_news_cache = {"time": 0.0, "data": []}
_news_lock = threading.Lock()
_image_locks = {path: threading.Lock() for path in IMAGES}
_image_failed = {path: 0.0 for path in IMAGES}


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
    for r in result["data"]:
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


def add_movement(rows, matches, now=None):
    """Position change since the previous match day, by taking the last match day's results off the table."""
    played = [m for m in matches if m["played"]]
    if not played:
        return
    last_day = max(m["date"] for m in played)
    now = now or datetime.datetime.now()
    # On a match day, arrows of the previous match day would be read as today's movement.
    if now.time() >= MOVEMENT_RESET and last_day < now.date() and any(m["date"] == now.date() for m in matches):
        return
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


def previous_matches(group, title, season):
    """The matches from the last good fetch, unless a match that was still to come has passed since."""
    today = datetime.date.today().isoformat()
    for c in (_standings or {}).get("classes", []):
        if (c["group"], c["title"], c["season"]) == (group, title, season):
            return [m for m in c["matches"] if not m["next"] or m["next"]["date"] >= today]
    return []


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
            for r in result["data"]
        ]
        if any(r["club"] for r in rows):
            title = html.unescape(title.strip())
            try:
                program = fetch_program(nonce, season, competition)
                add_movement(rows, program)
                matches = club_matches(rows, program)
            except Exception as e:
                matches = previous_matches(group, title, season)
                print(f"Programma {title} niet opgehaald: {e}", flush=True)
            classes.append({
                "group": group,
                "title": title,
                "season": season,
                "rows": rows,
                "matches": matches,
            })
    return classes


def check_nothing_vanished(classes):
    """A changed site looks like a page without classes; only believe that once it has lasted a while."""
    if _standings is None or time.time() - _standings["fetched"] > KEEP_VANISHED_SECONDS:
        return
    vanished = {c["group"] for c in _standings["classes"]} - {c["group"] for c in classes}
    if vanished:
        raise RuntimeError(f"Geen klassen meer gevonden voor {', '.join(sorted(vanished))}")


def standings_file():
    return os.path.join(CACHE_DIR, "standings.json")


def save_standings(standings):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(standings_file() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(standings, f)
        os.replace(standings_file() + ".tmp", standings_file())
    except OSError as e:
        print(f"Standen niet bewaard: {e}", flush=True)


def load_standings():
    """The standings from before a restart, or None."""
    try:
        with open(standings_file(), encoding="utf-8") as f:
            standings = json.load(f)
        return standings if standings["club"] == CLUB else None
    except FileNotFoundError:
        return None
    except Exception as e:
        print(f"Bewaarde standen onleesbaar: {e}", flush=True)
        return None


def refresh_standings_forever():
    """Fetches in the background, so a page request never waits for nkbuitslagen.nl."""
    global _standings, _refreshed_at
    failures = 0
    while True:
        try:
            classes = []
            for group, url in PAGES:
                classes.extend(fetch_group(group, url))
            check_nothing_vanished(classes)
            _standings = {
                "club": CLUB,
                "updated": time.strftime("%d-%m-%Y %H:%M"),
                "fetched": time.time(),
                "classes": classes,
            }
            _refreshed_at = time.monotonic()
            save_standings(_standings)
            failures = 0
            delay = CACHE_SECONDS
        except Exception as e:
            # The last good standings stay on screen while the site is briefly unreachable.
            failures += 1
            delay = 60 if failures <= QUICK_RETRIES else CACHE_SECONDS
            print(f"Ophalen mislukt, nieuwe poging over {delay} seconden: {e}", flush=True)
        _first_fetch_done.set()
        time.sleep(delay)


def get_standings():
    _first_fetch_done.wait(timeout=60)
    if _standings is None:
        raise RuntimeError("De standen konden (nog) niet worden opgehaald")
    stale = _refreshed_at is None or time.monotonic() - _refreshed_at > STALE_SECONDS
    return {**_standings, "stale": stale}


def page_alive():
    return time.monotonic() - _page_seen_at <= PAGE_SILENT_SECONDS


def get_news():
    """Recent news titles from the club site; old news is left out so the banner never looks stale."""
    with _news_lock:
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
    name, url = IMAGES[path]
    if not url:
        raise FileNotFoundError(f"Geen URL ingesteld voor {name}")
    # The URL is part of the file name, so a changed KL_LOGO or KL_BACKGROUND is downloaded without clearing the cache.
    file = os.path.join(CACHE_DIR, f"{name}-{hashlib.sha1(url.encode()).hexdigest()[:12]}.img")
    with _image_locks[path]:
        if not os.path.exists(file):
            if time.time() - _image_failed[path] < IMAGE_RETRY_SECONDS:
                raise RuntimeError("vorige download mislukte, later opnieuw")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = resp.read()
            except Exception:
                _image_failed[path] = time.time()
                raise
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(file + ".tmp", "wb") as f:
                f.write(data)
            os.replace(file + ".tmp", file)
            for old in glob.glob(os.path.join(CACHE_DIR, f"{name}*.img")):
                if old != file:
                    os.remove(old)
        with open(file, "rb") as f:
            return f.read()


def image_type(data):
    for magic, mime in IMAGE_TYPES:
        if data.startswith(magic):
            return mime
    if b"<svg" in data[:1000]:
        return "image/svg+xml"
    return "application/octet-stream"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=os.path.join(HERE, "web"), **kwargs)

    def do_GET(self):
        global _page_seen_at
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
        if self.path.startswith("/api/page-alive"):
            self.send_response(200 if page_alive() else 503)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/api/version"):
            # Someone watching along on another device says nothing about the TV.
            if self.client_address[0] == "127.0.0.1":
                _page_seen_at = time.monotonic()
            body = json.dumps({"version": VERSION, "label": VERSION_LABEL}).encode()
            self.send_response(200)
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
            self.send_header("Content-Type", image_type(body))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    print(f"Diashow voor '{CLUB}' op http://localhost:{PORT}", flush=True)
    _standings = load_standings()
    threading.Thread(target=refresh_standings_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
