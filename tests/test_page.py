"""Runs web/index.html in headless Chrome against the real server handler with fake data.

Chrome's virtual time fast-forwards the page's timers, so minutes of slideshow take a second.
Skipped when no Chrome, Chromium or Edge is installed; set CHROME to point at one.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server  # noqa: E402

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d4944415478da63f8ffff3f0005fe02fea7d6a4c70000000049454e44ae426082"
)


def find_browser():
    candidates = [
        os.environ.get("CHROME"),
        shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    return next((c for c in candidates if c and os.path.exists(c)), None)


BROWSER = find_browser()


def team(pos, name, points, move=0, club=False):
    return {"pos": pos, "team": name, "played": 2, "points": points,
            "w30": 1, "w21": 0, "l12": 0, "l03": 1, "club": club, "move": move}


def standings(classes=None):
    if classes is None:
        classes = [
            {"group": "Senioren", "title": "Hoofdklasse", "season": "2026",
             "rows": [team(1, "<b>Rivaal</b> 1", 6, move=2), team(2, "De Toekomst 1", 4, move=-1, club=True),
                      team(3, "Rivaal 2", 1)],
             "matches": [{"team": "De Toekomst 1",
                          "last": {"date": "2026-12-13", "home": True, "opponent": "Nooit Gedacht 1", "score": [0, 3]},
                          "next": {"date": "2027-02-21", "home": False, "opponent": "Lattrop 1"}}]},
            {"group": "Junioren", "title": "B Klasse", "season": "2026",
             "rows": [team(1, "De Toekomst B1", 3, club=True), team(2, "De Toekomst B2", 0, club=True)],
             "matches": [{"team": "De Toekomst B1",
                          "last": {"date": "2026-12-06", "home": False, "opponent": "Rivaal B1", "score": [3, 0]},
                          "next": None},
                         {"team": "De Toekomst B2", "last": None, "next": None}]},
        ]
    return {"club": "De Toekomst", "updated": "17-12-2026 10:00", "classes": classes}


def slides(dom):
    """(classes, style) of every slide, in order."""
    return [(re.search(r'class="([^"]*)"', attrs).group(1), (re.search(r'style="([^"]*)"', attrs) or [None, ""])[1])
            for attrs in re.findall(r"<section ([^>]*)>", dom)]


def active_index(dom):
    return [i for i, (cls, _) in enumerate(slides(dom)) if "active" in cls.split()]


# On GitHub Actions a missing browser must fail the run, not quietly skip the page tests.
@unittest.skipUnless(BROWSER or os.environ.get("CI"), "geen Chrome, Chromium of Edge gevonden (zet CHROME)")
class PageTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(BROWSER, "geen Chrome, Chromium of Edge gevonden (zet CHROME)")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        web = os.path.join(self.tmp, "web")
        os.makedirs(os.path.join(web, "logos"))
        shutil.copy(os.path.join(ROOT, "web", "index.html"), web)
        self.write("config.json", {})
        self.write("sponsors.json", [])

        self.requests = []
        self.version_calls = 0
        test = self

        class RecordingHandler(server.Handler):
            def do_GET(self):
                test.requests.append(self.path)
                if self.path.startswith("/api/version"):
                    test.version_calls += 1
                super().do_GET()
                if self.path.startswith("/api/version") and test.on_version:
                    test.on_version(test.version_calls)

        self.on_version = None
        self.standings = mock.Mock(return_value=standings())
        self.news = mock.Mock(return_value=[])
        self.image = mock.Mock(return_value=PNG)
        for name, value in {"HERE": self.tmp, "get_standings": self.standings, "get_news": self.news,
                            "get_image": self.image, "VERSION": "v1", "VERSION_LABEL": "0.4"}.items():
            patcher = mock.patch.object(server, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), RecordingHandler)
        self.httpd.handle_error = lambda *args: None
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def write(self, name, content):
        with open(os.path.join(self.tmp, "web", name), "w", encoding="utf-8") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))

    def page(self, query="", seconds=2, until=None):
        """The page's HTML after it has run for the given number of (virtual) seconds.

        Chrome restarts the time budget on every reload, so a page that keeps reloading never finishes:
        pass until, and Chrome is stopped as soon as it returns true.
        """
        profile = tempfile.mkdtemp(dir=self.tmp)
        cmd = [BROWSER, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               f"--user-data-dir={profile}", "--window-size=1920,1080", "--hide-scrollbars",
               f"--virtual-time-budget={int(seconds * 1000)}", "--dump-dom",
               f"http://127.0.0.1:{self.httpd.server_port}/{query}"]
        if sys.platform.startswith("linux"):
            cmd.insert(1, "--no-sandbox")
        if until:
            with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as chrome:
                deadline = time.time() + 60
                while not until() and chrome.poll() is None and time.time() < deadline:
                    time.sleep(0.1)
                chrome.kill()
            return None
        result = subprocess.run(cmd, capture_output=True, timeout=120)
        # Only what the page rendered: the script's own source contains the same texts.
        return result.stdout.decode("utf-8").split("<script>")[0]

    def assertShows(self, text, dom, msg=None):
        self.assertTrue(text in dom, msg or f"{text!r} staat niet op de pagina")

    def assertHides(self, text, dom, msg=None):
        self.assertFalse(text in dom, msg or f"{text!r} staat onterecht op de pagina")

    def test_header_and_footer(self):
        dom = self.page()
        self.assertShows("Klootschieten · De Toekomst", dom)
        self.assertShows("Bijgewerkt 17-12-2026 10:00", dom)
        self.assertShows('<img class="logo"', dom)

    def test_stale_standings_are_marked_until_fresh(self):
        self.assertHides("Niet actueel", self.page())
        stale = {**standings(), "stale": True}
        self.standings.return_value = stale
        self.assertShows('<div class="updated stale" id="updated">⚠ Niet actueel · bijgewerkt 17-12-2026', self.page())
        self.standings.side_effect = [stale, standings()]
        self.assertHides("Niet actueel", self.page(seconds=62), "retried after a minute instead of ten")

    def test_version_in_footer(self):
        self.assertShows('<div class="version" id="version">v0.4</div>', self.page())

    def test_no_version_without_git(self):
        server.VERSION_LABEL = ""
        self.assertShows('<div class="version" id="version"></div>', self.page())

    def test_logo_disappears_when_missing(self):
        self.image.side_effect = OSError("down")
        with mock.patch("builtins.print"):
            self.assertHides('<img class="logo"', self.page())

    def test_one_slide_per_class_after_the_matches_slide(self):
        dom = self.page()
        self.assertEqual([cls for cls, _ in slides(dom)], ["slide matches active", "slide", "slide"])
        self.assertEqual(len(re.findall(r'class="dot( active)?"', dom)), 3)
        self.assertShows('<div class="dot active">', dom)
        self.assertShows("<h1>Hoofdklasse</h1>", dom)
        self.assertShows("<h1>B Klasse</h1>", dom)

    def test_standings_table(self):
        dom = self.page()
        self.assertRegex(dom, r'<tr class="club">\s*<td class="pos">2</td>\s*<td class="move"><span class="down">▼1</span>')
        self.assertShows('<span class="up">▲2</span>', dom)
        self.assertShows("&lt;b&gt;Rivaal&lt;/b&gt; 1", dom, "team names are escaped")
        self.assertHides("<b>Rivaal</b>", dom)

    def test_matches_slide(self):
        dom = self.page()
        self.assertShows("Vorige en volgende", dom)
        self.assertRegex(dom, r'13 dec\w*\.? · thuis</span>Nooit Gedacht 1')
        self.assertShows('<span class="loss">0-3</span>', dom)
        self.assertRegex(dom, r'21 feb\w*\.? · uit</span>Lattrop 1')
        self.assertShows('<span class="win">3-0</span>', dom)
        self.assertShows("Geen wedstrijden meer", dom)
        self.assertShows('<td class="none">–</td>', dom)

    def test_slides_rotate_and_wrap_around(self):
        self.assertEqual(active_index(self.page("?seconds=5", seconds=6)), [1])
        self.assertEqual(active_index(self.page("?seconds=5", seconds=11)), [2])
        self.assertEqual(active_index(self.page("?seconds=5", seconds=16)), [0])

    def test_long_class_gets_smaller_text(self):
        many = [team(i, f"Team {i}", 30 - i) for i in range(1, 31)]
        few = [team(1, "De Toekomst 1", 3, club=True)]
        self.standings.return_value = standings([
            {"group": "Senioren", "title": "Groot", "season": "2026", "rows": many, "matches": []},
            {"group": "Senioren", "title": "Klein", "season": "2026", "rows": few, "matches": []},
        ])
        styles = [style for _, style in slides(self.page())]
        self.assertEqual(len(styles), 2, "no matches slide when there are no matches")
        big, small = (float(re.search(r"--row-font: ([\d.]+)vh", s).group(1)) for s in styles)
        self.assertEqual(small, 4.5)
        self.assertLess(big, 3)
        self.assertGreaterEqual(big, 1.5)

    def test_no_classes(self):
        self.standings.return_value = standings([])
        self.assertShows("Geen standen gevonden voor De Toekomst.", self.page())

    def test_server_error_shows_message_then_recovers(self):
        self.standings.side_effect = [RuntimeError("down"), standings()]
        self.assertShows("Standen konden niet worden opgehaald", self.page())
        self.standings.side_effect = [RuntimeError("down"), standings()]
        dom = self.page(seconds=62)
        self.assertHides("Standen konden niet worden opgehaald", dom)
        self.assertShows("<h1>Hoofdklasse</h1>", dom)

    def test_new_standings_are_picked_up(self):
        changed = standings()
        changed["classes"][0]["title"] = "Hoofdklasse nieuw"
        self.standings.side_effect = [standings(), changed]
        dom = self.page("?refresh=1", seconds=62)
        self.assertShows("<h1>Hoofdklasse nieuw</h1>", dom)

    def test_colours_from_config(self):
        self.write("config.json", {"photo": False, "accent": "#f00", "accentOpacity": 0.5, "overlay": "#112233",
                                   "overlayOpacity": 0.3, "background": "#010203", "text": "#eeeeee",
                                   "accentText": "#000000", "highlight": "#00ff00"})
        dom = self.page()
        root = re.search(r'<html lang="nl" style="([^"]*)"', dom).group(1)
        for expected in ("--accent: #f00", "--accent-row: rgba(255, 0, 0, 0.5)", "--overlay: rgba(17, 34, 51, 0.3)",
                         "--bg: #010203", "--text: #eeeeee", "--accent-text: #000000", "--highlight: #00ff00"):
            self.assertShows(expected, root)
        self.assertShows('<body class="no-photo">', dom)

    def test_broken_config_still_shows_standings(self):
        self.write("config.json", "{ kapot")
        dom = self.page()
        self.assertShows("<h1>Hoofdklasse</h1>", dom)
        self.assertShows("<body>", dom)

    def test_banner(self):
        with open(os.path.join(self.tmp, "web", "logos", "bakker.png"), "wb") as f:
            f.write(PNG)
        self.write("sponsors.json", [
            {"text": "Bakkerij <Jansen>"},
            {"logo": "logos/bakker.png"},
            {"news": "Nieuws: {titel}", "count": 2, "fallback": "Geen nieuws"},
        ])
        self.news.return_value = ["Eerste", "Tweede", "Derde"]
        dom = self.page()
        self.assertShows('<div class="banner on"', dom)
        self.assertShows("Bakkerij &lt;Jansen&gt;", dom)
        self.assertShows('<img src="logos/bakker.png"', dom)
        self.assertShows("Nieuws: Eerste", dom)
        self.assertShows("Nieuws: Tweede", dom)
        self.assertHides("Derde", dom)
        self.assertHides("Geen nieuws", dom)
        track = re.search(r'<div class="banner-track" id="bannerTrack" style="([^"]*)">(.*?)</div></div>', dom, re.S)
        self.assertRegex(track.group(1), r"--banner-seconds: [\d.]+s")
        self.assertEqual(track.group(2).count('class="ad"') % 8, 0, "the items are doubled for a seamless loop")

    def test_banner_shows_ads_from_first_through_last_day(self):
        def day(offset):
            return (datetime.date.today() + datetime.timedelta(days=offset)).isoformat()
        self.write("sponsors.json", [
            {"text": "Vandaag", "from": day(0), "until": day(0)},
            {"text": "Verlopen", "from": day(-9), "until": day(-1)},
            {"text": "Toekomstig", "from": day(1), "until": day(9)},
        ])
        dom = self.page()
        self.assertShows("Vandaag", dom)
        self.assertHides("Verlopen", dom)
        self.assertHides("Toekomstig", dom)

    def test_banner_wider_than_screen_appears_twice_for_a_seamless_loop(self):
        self.write("sponsors.json", [{"text": "Lange reclame " * 40}])
        self.assertEqual(self.page().count('<div class="ad">'), 2)

    def test_banner_news_fallback(self):
        self.write("sponsors.json", [{"news": "Nieuws: {titel}", "fallback": "Geen nieuws"},
                                     {"news": "Ook: {titel}"}, {"text": "Sponsor"}])
        dom = self.page()
        self.assertShows("Geen nieuws", dom)
        self.assertHides("Ook:", dom)
        self.assertShows("Sponsor", dom)

    def test_banner_without_news_service(self):
        self.write("sponsors.json", [{"news": "Nieuws: {titel}", "fallback": "Geen nieuws"}, {"text": "Sponsor"}])
        self.news.side_effect = RuntimeError("down")
        dom = self.page()
        self.assertShows("Sponsor", dom)
        self.assertHides("Nieuws", dom)

    def test_empty_banner_is_hidden(self):
        self.assertShows('<div class="banner" id="banner">', self.page())

    def test_reloads_when_the_server_runs_a_new_version(self):
        def bump(calls):
            if calls == 1:
                server.VERSION = "v2"
        self.on_version = bump
        self.page(seconds=125)
        self.assertEqual(self.requests.count("/"), 2)

    def test_no_reload_while_the_version_stays_the_same(self):
        self.page(seconds=125)
        self.assertEqual(self.requests.count("/"), 1)
        self.assertGreaterEqual(self.version_calls, 2)

    def test_periodic_reload(self):
        # reload=0.01 hours is 36 seconds; before reloading, the page checks the server answers.
        self.page("?reload=0.01", seconds=40, until=lambda: self.requests.count("/?reload=0.01") >= 2)
        self.assertGreaterEqual(self.requests.count("/?reload=0.01"), 2)
        self.assertGreaterEqual(self.requests.count("/"), 1)


if __name__ == "__main__":
    unittest.main()
