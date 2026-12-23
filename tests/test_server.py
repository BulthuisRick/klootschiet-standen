import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402
from fakesite import FakeSite, days, match, row, site_date  # noqa: E402

TEAM = "De Toekomst 1"


class StopLoop(Exception):
    pass


def standings_rows(*teams):
    """Rows as fetch_group builds them; each team is (name, points, w30, w21, l12, l03)."""
    return [
        {"pos": i, "team": t[0], "played": sum(t[2:]), "points": t[1],
         "w30": t[2], "w21": t[3], "l12": t[4], "l03": t[5], "club": t[0].startswith("De Toekomst")}
        for i, t in enumerate(teams, 1)
    ]


def program_match(date, home, away, home_score=0, away_score=0):
    return {"date": date, "home": home, "away": away, "home_score": home_score,
            "away_score": away_score, "played": home_score + away_score > 0}


class HttpTest(unittest.TestCase):
    @staticmethod
    def response(text):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = text.encode()
        return resp

    def test_get(self):
        with mock.patch.object(server.urllib.request, "urlopen", return_value=self.response("héllo")) as urlopen:
            self.assertEqual(server.http("https://example.org/"), "héllo")
        req = urlopen.call_args.args[0]
        self.assertEqual((req.get_method(), req.data), ("GET", None))
        self.assertEqual(req.get_header("User-agent"), server.USER_AGENT)
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 20)

    def test_post_sends_form(self):
        with mock.patch.object(server.urllib.request, "urlopen", return_value=self.response("{}")) as urlopen:
            server.http(server.AJAX_URL, {"action": "x", "nonce": "a b"})
        req = urlopen.call_args.args[0]
        self.assertEqual((req.get_method(), req.data), ("POST", b"action=x&nonce=a+b"))


class ParseDateTest(unittest.TestCase):
    def test_every_month(self):
        for month in range(1, 13):
            date = datetime.date(2026, month, 9)
            self.assertEqual(server.parse_date(site_date(date)), date)

    def test_month_with_capital(self):
        self.assertEqual(server.parse_date("1 Maart 2027"), datetime.date(2027, 3, 1))


class FetchProgramTest(unittest.TestCase):
    def test_maps_rows_and_unescapes_names(self):
        site = FakeSite()
        competition = site.add("Senioren", "Klasse 1", [], program=[
            match(datetime.date(2026, 12, 13), "Nooit &amp; Gedacht 1", TEAM, 2, 1),
            match(datetime.date(2027, 2, 21), TEAM, "Lattrop 1", None, None),
        ])
        with mock.patch.object(server, "http", site):
            matches = server.fetch_program("abc123", "2026", competition)
        self.assertEqual(matches, [
            program_match(datetime.date(2026, 12, 13), "Nooit & Gedacht 1", TEAM, 2, 1),
            program_match(datetime.date(2027, 2, 21), TEAM, "Lattrop 1"),
        ])
        self.assertTrue(matches[0]["played"])
        self.assertFalse(matches[1]["played"])

    def test_empty_program(self):
        site = FakeSite()
        competition = site.add("Senioren", "Klasse 1", [])
        with mock.patch.object(server, "http", site):
            self.assertEqual(server.fetch_program("abc123", "2026", competition), [])


class AddMovementTest(unittest.TestCase):
    def test_no_played_matches_leaves_rows_alone(self):
        rows = standings_rows(("A", 0, 0, 0, 0, 0), ("B", 0, 0, 0, 0, 0))
        server.add_movement(rows, [program_match(days(7), "A", "B")])
        self.assertNotIn("move", rows[0])

    def test_only_the_last_match_day_is_taken_off(self):
        # Before the last day: A 9, B 6, C 5, D 4. On it B beat A 3-0 and C beat D 2-1.
        rows = standings_rows(
            ("B", 9, 3, 0, 0, 1),
            ("A", 9, 3, 0, 0, 1),
            ("C", 7, 1, 2, 0, 1),
            ("D", 5, 1, 0, 2, 1),
        )
        last_day, earlier = datetime.date(2026, 12, 13), datetime.date(2026, 11, 29)
        matches = [
            program_match(earlier, "A", "D", 3, 0),
            program_match(last_day, "B", "A", 3, 0),
            program_match(last_day, "C", "D", 2, 1),
            program_match(days(30), "A", "C"),
        ]
        server.add_movement(rows, matches)
        self.assertEqual({r["team"]: r["move"] for r in rows}, {"B": 1, "A": -1, "C": 0, "D": 0})
        self.assertEqual(rows[0]["points"], 9, "the shown table must not change")

    def test_equal_points_are_ranked_by_three_nil_wins(self):
        # Before the last day X and Y both had 6 points; X with two 3-0 wins ranks above Y with three 2-1 wins.
        rows = standings_rows(("Y", 9, 1, 3, 0, 0), ("X", 7, 2, 0, 1, 0))
        last_day = datetime.date(2026, 12, 13)
        server.add_movement(rows, [
            program_match(last_day, "Y", "Z", 3, 0),
            program_match(last_day, "Z", "X", 2, 1),
        ])
        self.assertEqual({r["team"]: r["move"] for r in rows}, {"Y": 1, "X": -1})

    def test_full_tie_keeps_current_order(self):
        rows = standings_rows(("A", 3, 1, 0, 0, 0), ("B", 3, 1, 0, 0, 0))
        server.add_movement(rows, [program_match(datetime.date(2026, 12, 13), "Z", "Q", 3, 0)])
        self.assertEqual([r["move"] for r in rows], [0, 0])

    def test_every_score_is_taken_off_the_right_column(self):
        rows = standings_rows(("A", 3, 1, 0, 0, 0), ("B", 2, 0, 1, 0, 0), ("C", 1, 0, 0, 1, 0), ("D", 0, 0, 0, 0, 1))
        last_day = datetime.date(2026, 12, 13)
        server.add_movement(rows, [program_match(last_day, "A", "D", 3, 0), program_match(last_day, "B", "C", 2, 1)])
        self.assertEqual([r["move"] for r in rows], [0, 0, 0, 0])

    def moves_on_match_day(self, hour, minute, *today_score):
        """B passed A on the previous match day; today A plays B."""
        rows = standings_rows(("B", 6, 2, 0, 0, 0), ("A", 5, 1, 1, 0, 0))
        today = datetime.date(2026, 12, 13)
        server.add_movement(rows, [
            program_match(datetime.date(2026, 11, 29), "B", "C", 3, 0),
            program_match(today, "A", "B", *today_score),
        ], datetime.datetime.combine(today, datetime.time(hour, minute)))
        return [r.get("move") for r in rows]

    def test_match_day_keeps_old_arrows_before_nine(self):
        self.assertEqual(self.moves_on_match_day(8, 59), [1, -1])

    def test_match_day_hides_old_arrows_from_nine(self):
        self.assertEqual(self.moves_on_match_day(9, 0), [None, None])

    def test_first_result_of_the_match_day_brings_arrows_back(self):
        self.assertEqual(self.moves_on_match_day(14, 0, 0, 3), [1, -1])


class DescribeTest(unittest.TestCase):
    def test_home_match_played(self):
        m = program_match(datetime.date(2026, 12, 13), TEAM, "Rivaal 1", 1, 2)
        self.assertEqual(server.describe(m, TEAM),
                         {"date": "2026-12-13", "home": True, "opponent": "Rivaal 1", "score": [1, 2]})

    def test_away_match_score_is_from_own_side(self):
        m = program_match(datetime.date(2026, 12, 13), "Rivaal 1", TEAM, 1, 2)
        self.assertEqual(server.describe(m, TEAM),
                         {"date": "2026-12-13", "home": False, "opponent": "Rivaal 1", "score": [2, 1]})

    def test_unplayed_match_has_no_score(self):
        m = program_match(datetime.date(2027, 2, 21), "Rivaal 1", TEAM)
        self.assertNotIn("score", server.describe(m, TEAM))


class ClubMatchesTest(unittest.TestCase):
    def test_last_and_next_match_per_club_team(self):
        rows = standings_rows((TEAM, 6, 2, 0, 0, 0), ("Rivaal 1", 3, 1, 0, 0, 0), ("De Toekomst 2", 0, 0, 0, 0, 0))
        matches = [
            program_match(days(-14), TEAM, "Rivaal 1", 3, 0),
            program_match(days(-7), "Rivaal 2", TEAM, 0, 3),
            program_match(days(-1), TEAM, "Rivaal 3"),  # past but not entered yet: not the next match
            program_match(days(14), TEAM, "Rivaal 5"),
            program_match(days(7), "Rivaal 4", TEAM),
            program_match(days(3), "Rivaal 1", "Rivaal 2"),
        ]
        self.assertEqual(server.club_matches(rows, matches), [
            {"team": TEAM,
             "last": {"date": days(-7).isoformat(), "home": False, "opponent": "Rivaal 2", "score": [3, 0]},
             "next": {"date": days(7).isoformat(), "home": False, "opponent": "Rivaal 4"}},
            {"team": "De Toekomst 2", "last": None, "next": None},
        ])

    def test_match_today_counts_as_next(self):
        rows = standings_rows((TEAM, 0, 0, 0, 0, 0))
        result = server.club_matches(rows, [program_match(days(0), TEAM, "Rivaal 1")])
        self.assertEqual(result[0]["next"]["date"], days(0).isoformat())


class FetchGroupTest(unittest.TestCase):
    def test_keeps_only_classes_with_a_club_team(self):
        site = FakeSite()
        site.add("Senioren", "Hoofdklasse & meer", [row(1, "Rivaal 1", 3, w30=1), row(2, "de toekomst 1", 0, l03=1)],
                 program=[match(days(-7), "Rivaal 1", "de toekomst 1", 3, 0)])
        site.add("Senioren", "Klasse 2", [row(1, "Rivaal 2", 3, w30=1)])
        with mock.patch.object(server, "http", site):
            classes = server.fetch_group("Senioren", server.PAGES[0][1])
        self.assertEqual(len(classes), 1)
        cls = classes[0]
        self.assertEqual((cls["group"], cls["title"], cls["season"]), ("Senioren", "Hoofdklasse & meer", "2026"))
        self.assertEqual([r["club"] for r in cls["rows"]], [False, True], "club match ignores case")
        self.assertEqual(cls["rows"][1], {"pos": 2, "team": "de toekomst 1", "played": 1, "points": 0,
                                          "w30": 0, "w21": 0, "l12": 0, "l03": 1, "club": True, "move": 0})
        self.assertEqual(cls["matches"][0]["last"]["score"], [0, 3])
        programs = [d for _, d in site.calls if d and d["action"] == "rcm_get_program_table"]
        self.assertEqual(len(programs), 1, "no program is fetched for classes without a club team")

    def test_failing_program_keeps_the_standings(self):
        site = FakeSite()
        site.add("Senioren", "Klasse 1", [row(1, TEAM, 3, w30=1)], program=OSError("time-out"))
        with mock.patch.object(server, "http", site), mock.patch("builtins.print"):
            classes = server.fetch_group("Senioren", server.PAGES[0][1])
        self.assertEqual(classes[0]["rows"][0]["team"], TEAM)
        self.assertNotIn("move", classes[0]["rows"][0])
        self.assertEqual(classes[0]["matches"], [], "unknown is not the same as no more matches")

    def test_failing_program_keeps_the_previous_matches(self):
        def fetch(next_date, season="2026"):
            matches = [{"team": TEAM, "last": None, "next": {"date": next_date.isoformat()}}]
            old = {"classes": [{"group": "Senioren", "title": "Klasse 1", "season": "2026", "matches": matches}]}
            site = FakeSite()
            site.add("Senioren", "Klasse 1", [row(1, TEAM, 3, w30=1)], program=OSError("time-out"), season=season)
            with mock.patch.object(server, "http", site), mock.patch.object(server, "_standings", old), \
                    mock.patch("builtins.print"):
                return server.fetch_group("Senioren", server.PAGES[0][1])[0]["matches"] == matches
        self.assertTrue(fetch(days(0)))
        self.assertFalse(fetch(days(-1)), "a next match in the past is not shown")
        self.assertFalse(fetch(days(0), season="2027"))

    def test_error_answer_is_not_an_empty_class(self):
        site = FakeSite()
        site.add("Senioren", "Klasse 1", [row(1, TEAM, 3, w30=1)])
        answer = lambda url, data=None: json.dumps({"error": "x"}) if data else site(url)
        with mock.patch.object(server, "http", answer), self.assertRaises(KeyError):
            server.fetch_group("Senioren", server.PAGES[0][1])

    def test_page_without_nonce_fails(self):
        site = FakeSite(nonce=None)
        with mock.patch.object(server, "http", site):
            with self.assertRaisesRegex(RuntimeError, "Geen nonce"):
                server.fetch_group("Senioren", server.PAGES[0][1])


class StandingsTest(unittest.TestCase):
    def setUp(self):
        cache = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, cache)
        for name, value in {"CACHE_DIR": cache, "_standings": None, "_refreshed_at": None}.items():
            patcher = mock.patch.object(server, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        server._first_fetch_done.clear()

    @staticmethod
    def site(*groups):
        site = FakeSite()
        for group in groups:
            site.add(group, "Klasse 1", [row(1, TEAM, 3, w30=1)])
        return site

    def run_loop_once(self, site):
        with mock.patch.object(server, "http", site), \
                mock.patch.object(server.time, "sleep", side_effect=StopLoop) as sleep, \
                mock.patch("builtins.print"):
            with self.assertRaises(StopLoop):
                server.refresh_standings_forever()
        return sleep.call_args.args[0]

    def test_refresh_combines_both_pages(self):
        site = FakeSite()
        site.add("Senioren", "Klasse 1", [row(1, TEAM, 3, w30=1)])
        site.add("Junioren", "B Klasse", [row(1, "De Toekomst B1", 3, w30=1)])
        delay = self.run_loop_once(site)
        self.assertEqual(delay, server.CACHE_SECONDS)
        data = server.get_standings()
        self.assertEqual(data["club"], server.CLUB)
        self.assertRegex(data["updated"], r"^\d\d-\d\d-\d{4} \d\d:\d\d$")
        self.assertEqual([(c["group"], c["title"]) for c in data["classes"]],
                         [("Senioren", "Klasse 1"), ("Junioren", "B Klasse")])

    def test_failed_refresh_keeps_old_standings_and_retries_in_a_minute(self):
        old = {"club": server.CLUB, "updated": "x", "classes": []}
        server._standings = old
        site = mock.Mock(side_effect=OSError("site down"))
        self.assertEqual(self.run_loop_once(site), 60)
        self.assertEqual(server.get_standings(), {**old, "stale": True})

    def test_long_outage_slows_down_until_the_next_success(self):
        down, up = OSError("site down"), []
        quick, slow = [60] * server.QUICK_RETRIES, server.CACHE_SECONDS
        fetches = [down] * (server.QUICK_RETRIES + 2) + [up, up] + [down]
        with mock.patch.object(server, "fetch_group", side_effect=fetches), \
                mock.patch.object(server.time, "sleep", side_effect=[None] * (len(fetches) - 2) + [StopLoop]) as sleep, \
                mock.patch("builtins.print"), self.assertRaises(StopLoop):
            server.refresh_standings_forever()
        self.assertEqual([c.args[0] for c in sleep.call_args_list], quick + [slow, slow] + [slow] + [60])

    def test_vanished_group_keeps_old_standings_for_a_week(self):
        self.run_loop_once(self.site("Senioren", "Junioren"))
        both = server._standings
        for remaining in ((), ("Senioren",)):
            self.assertEqual(self.run_loop_once(self.site(*remaining)), 60)
            self.assertIs(server._standings, both)
        both["fetched"] -= server.KEEP_VANISHED_SECONDS + 1
        self.assertEqual(self.run_loop_once(self.site("Senioren")), server.CACHE_SECONDS)
        self.assertEqual([c["group"] for c in server._standings["classes"]], ["Senioren"])

    def test_stale_after_a_few_hours(self):
        self.run_loop_once(self.site("Senioren"))
        self.assertFalse(server.get_standings()["stale"])
        server._refreshed_at -= server.STALE_SECONDS + 1
        self.assertTrue(server.get_standings()["stale"])

    def test_standings_survive_a_restart(self):
        self.run_loop_once(self.site("Senioren"))
        before = server._standings
        server._standings, server._refreshed_at = server.load_standings(), None
        self.run_loop_once(mock.Mock(side_effect=OSError("no internet")))
        self.assertEqual(server.get_standings(), {**before, "stale": True})
        with mock.patch.object(server, "CLUB", "Andere club"):
            self.assertIsNone(server.load_standings())

    def test_unusable_saved_standings_are_ignored(self):
        self.assertIsNone(server.load_standings())
        for content in ("", "[]", "{}"):
            with open(server.standings_file(), "w") as f:
                f.write(content)
            with mock.patch("builtins.print"):
                self.assertIsNone(server.load_standings())

    def test_full_disk_does_not_stop_the_refresh(self):
        with mock.patch.object(server.os, "replace", side_effect=OSError("disk full")):
            self.assertEqual(self.run_loop_once(self.site("Senioren")), server.CACHE_SECONDS)
        self.assertFalse(server.get_standings()["stale"])

    def test_first_refresh_failing_gives_an_error(self):
        self.run_loop_once(mock.Mock(side_effect=OSError("site down")))
        with self.assertRaisesRegex(RuntimeError, "niet worden opgehaald"):
            server.get_standings()


class NewsTest(unittest.TestCase):
    def setUp(self):
        server._news_cache.update(time=0.0, data=[])
        self.addCleanup(server._news_cache.update, time=0.0, data=[])

    @staticmethod
    def post(title, days_ago):
        date = datetime.datetime.now() - datetime.timedelta(days=days_ago)
        return {"date": date.strftime("%Y-%m-%dT%H:%M:%S"), "title": {"rendered": title}}

    def test_recent_titles_only_and_cached(self):
        posts = [self.post(" Kampioen &amp; feest ", 1), self.post("Oud nieuws", server.NEWS_MAX_DAYS + 1)]
        site = mock.Mock(return_value=json.dumps(posts))
        with mock.patch.object(server, "http", site):
            self.assertEqual(server.get_news(), ["Kampioen & feest"])
            self.assertEqual(server.get_news(), ["Kampioen & feest"])
        site.assert_called_once_with(server.NEWS_URL)

    def test_failure_keeps_previous_news(self):
        server._news_cache["data"] = ["Eerder nieuws"]
        with mock.patch.object(server, "http", side_effect=OSError("down")), mock.patch("builtins.print"):
            self.assertEqual(server.get_news(), ["Eerder nieuws"])

    def test_no_news_url(self):
        with mock.patch.object(server, "NEWS_URL", ""), mock.patch.object(server, "http") as site:
            self.assertEqual(server.get_news(), [])
        site.assert_not_called()


class ImageTest(unittest.TestCase):
    URL = "https://example.org/logo.png"

    def setUp(self):
        self.cache = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.cache)
        for name, value in {
            "CACHE_DIR": self.cache,
            "IMAGES": {"/logo": ("logo", self.URL)},
            "_image_locks": {"/logo": threading.Lock()},
            "_image_failed": {"/logo": 0.0},
        }.items():
            patcher = mock.patch.object(server, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def response(data):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = data
        return resp

    def test_downloads_once_and_removes_older_files(self):
        old = os.path.join(self.cache, "logo.img")
        other = os.path.join(self.cache, "background.img")
        for f in (old, other):
            with open(f, "wb") as fh:
                fh.write(b"old")
        with mock.patch.object(server.urllib.request, "urlopen", return_value=self.response(b"\x89PNGdata")) as urlopen:
            self.assertEqual(server.get_image("/logo"), b"\x89PNGdata")
            self.assertEqual(server.get_image("/logo"), b"\x89PNGdata")
        urlopen.assert_called_once()
        files = sorted(os.listdir(self.cache))
        self.assertEqual(len(files), 2)
        self.assertIn("background.img", files)
        self.assertRegex(files[1], r"^logo-[0-9a-f]{12}\.img$")

    def test_other_url_gets_another_file(self):
        with mock.patch.object(server.urllib.request, "urlopen", return_value=self.response(b"one")):
            server.get_image("/logo")
        server.IMAGES["/logo"] = ("logo", "https://example.org/other.png")
        with mock.patch.object(server.urllib.request, "urlopen", return_value=self.response(b"two")):
            self.assertEqual(server.get_image("/logo"), b"two")
        self.assertEqual(len(os.listdir(self.cache)), 1, "the file of the old URL is removed")

    def test_failed_download_waits_before_retrying(self):
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=OSError("down")) as urlopen:
            with self.assertRaises(OSError):
                server.get_image("/logo")
            with self.assertRaisesRegex(RuntimeError, "later opnieuw"):
                server.get_image("/logo")
        urlopen.assert_called_once()
        server._image_failed["/logo"] = time.time() - server.IMAGE_RETRY_SECONDS - 1
        with mock.patch.object(server.urllib.request, "urlopen", return_value=self.response(b"ok")):
            self.assertEqual(server.get_image("/logo"), b"ok")

    def test_empty_url(self):
        server.IMAGES["/logo"] = ("logo", "")
        with self.assertRaises(FileNotFoundError):
            server.get_image("/logo")


class ImageTypeTest(unittest.TestCase):
    def test_types(self):
        cases = {
            b"\x89PNG\r\n": "image/png",
            b"\xff\xd8\xff\xe0": "image/jpeg",
            b"GIF89a": "image/gif",
            b"RIFF\x00\x00\x00\x00WEBP": "image/webp",
            b'<?xml version="1.0"?><svg xmlns="x">': "image/svg+xml",
            b"something else": "application/octet-stream",
        }
        for data, expected in cases.items():
            self.assertEqual(server.image_type(data), expected, data)


class CodeVersionTest(unittest.TestCase):
    def test_git_commit(self):
        result = mock.Mock(stdout="abc123\n")
        with mock.patch.object(server.subprocess, "run", return_value=result):
            self.assertEqual(server.code_version(), "abc123")

    def test_start_time_without_git(self):
        with mock.patch.object(server.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertRegex(server.code_version(), r"^\d+\.\d+$")


class VersionLabelTest(unittest.TestCase):
    def label(self, described):
        with mock.patch.object(server, "git", return_value=described) as git:
            label = server.version_label()
        self.assertIn("--first-parent", git.call_args.args, "only merges into main count, not the commits inside a PR")
        return label

    def test_every_merge_adds_a_tenth(self):
        self.assertEqual(self.label("v0.1-0-g6f61581"), "0.1")
        self.assertEqual(self.label("v0.1-3-g6f61581"), "0.4")
        self.assertEqual(self.label("v0.9-1-g6f61581"), "0.10")

    def test_new_major_tag_starts_over(self):
        self.assertEqual(self.label("v1.0-2-g6f61581"), "1.2")

    def test_unknown_tag_or_no_git(self):
        self.assertEqual(self.label("v1.0rc-2-g6f61581"), "")
        with mock.patch.object(server, "git", side_effect=FileNotFoundError("git")):
            self.assertEqual(server.version_label(), "")

    def test_real_git_repository(self):
        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)

        def run(*args):
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                           check=True, capture_output=True)

        run("init", "-q", "-b", "main")
        run("commit", "-q", "--allow-empty", "-m", "start")
        run("tag", "v0.1")
        run("switch", "-q", "-c", "pr")
        run("commit", "-q", "--allow-empty", "-m", "pr commit 1")
        run("commit", "-q", "--allow-empty", "-m", "pr commit 2")
        run("switch", "-q", "main")
        run("merge", "-q", "--no-ff", "pr", "-m", "merge pr")
        with mock.patch.object(server, "HERE", repo):
            self.assertEqual(server.version_label(), "0.2", "a PR with two commits is one version step")


class HandlerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def test_standings(self):
        data = {"club": "De Toekomst", "updated": "x", "classes": []}
        with mock.patch.object(server, "get_standings", return_value=data):
            status, headers, body = self.get("/api/standings?t=1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), data)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_standings_error(self):
        with mock.patch.object(server, "get_standings", side_effect=RuntimeError("kapot")):
            status, _, body = self.get("/api/standings")
        self.assertEqual(status, 502)
        self.assertEqual(json.loads(body), {"error": "kapot"})

    def test_news(self):
        with mock.patch.object(server, "get_news", return_value=["Bericht"]):
            status, headers, body = self.get("/api/news")
        self.assertEqual((status, json.loads(body)), (200, ["Bericht"]))
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_version(self):
        with mock.patch.object(server, "VERSION", "abc123"), mock.patch.object(server, "VERSION_LABEL", "0.4"):
            status, headers, body = self.get("/api/version")
        self.assertEqual((status, json.loads(body)), (200, {"version": "abc123", "label": "0.4"}))
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_page_alive_until_the_page_goes_silent(self):
        silent = time.monotonic() - server.PAGE_SILENT_SECONDS - 1
        with mock.patch.object(server, "_page_seen_at", silent):
            self.assertEqual(self.get("/api/page-alive")[0], 503)
            self.get("/")
            self.assertEqual(self.get("/api/page-alive")[0], 503, "only the version check is a sign of life")
            self.get("/api/version")
            self.assertEqual(self.get("/api/page-alive")[0], 200)

    def test_other_devices_do_not_count_as_the_tv(self):
        silent = time.monotonic() - server.PAGE_SILENT_SECONDS - 1
        with mock.patch.object(server, "_page_seen_at", silent):
            handler = server.Handler.__new__(server.Handler)
            handler.path, handler.client_address = "/api/version", ("192.168.1.20", 5000)
            handler.request_version, handler.requestline, handler.wfile = "HTTP/1.1", "", mock.MagicMock()
            handler.do_GET()
            self.assertFalse(server.page_alive())

    def test_image(self):
        with mock.patch.object(server, "get_image", return_value=b"\x89PNGdata"):
            status, headers, body = self.get("/logo?v=2")
        self.assertEqual((status, body), (200, b"\x89PNGdata"))
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertEqual(headers["Cache-Control"], "max-age=86400")

    def test_missing_image(self):
        with mock.patch.object(server, "get_image", side_effect=OSError("down")), mock.patch("builtins.print"):
            status, _, _ = self.get("/background")
        self.assertEqual(status, 404)

    def test_static_files_come_from_web(self):
        status, _, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>Standen</title>", body)
        status, _, body = self.get("/sponsors.json")
        self.assertEqual(status, 200)
        json.loads(body)
        self.assertEqual(self.get("/server.py")[0], 404, "only the web folder is served")


@unittest.skipIf(sys.platform == "win32", "kiosk.sh draait alleen op Linux")
class KioskTest(unittest.TestCase):
    def run_kiosk(self, curl, browser):
        """Runs kiosk.sh with fake commands and returns how often the browser was started."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        log = os.path.join(tmp, "log")
        for name, script in {"curl": curl, "sleep": "exit 0",
                             "chromium-browser": 'echo x >> "$LOG"\n' + browser}.items():
            path = os.path.join(tmp, name)
            with open(path, "w") as f:
                f.write(f"#!/bin/bash\n{script}\n")
            os.chmod(path, 0o755)
        kiosk = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kiosk.sh")
        env = {**os.environ, "LOG": log, "PATH": tmp + os.pathsep + os.environ["PATH"]}
        subprocess.run(["bash", kiosk], env=env, check=True, timeout=20)
        with open(log) as f:
            return len(f.readlines())

    def test_restarts_after_a_crash_but_not_after_closing(self):
        self.assertEqual(self.run_kiosk("exit 0", '[ $(wc -l < "$LOG") -ge 3 ]'), 3)

    def test_restarts_a_browser_whose_page_hangs(self):
        curl = '[[ "$*" == *page-alive* ]] && [ $(wc -l < "$LOG") = 1 ] && echo 503; exit 0'
        # Exits 0 when killed, like closing it yourself, and must still come back.
        browser = '[ $(wc -l < "$LOG") -ge 2 ] && exit 0\ntrap "exit 0" TERM\nwhile true; do /bin/sleep 0.05; done'
        self.assertEqual(self.run_kiosk(curl, browser), 2)


class ConfigFilesTest(unittest.TestCase):
    """The Pi reads these straight from GitHub, so a typo would break the TV."""

    WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")

    def load(self, name):
        with open(os.path.join(self.WEB, name), encoding="utf-8") as f:
            return json.load(f)

    def test_config_json(self):
        config = self.load("config.json")
        for key in ("overlay", "background", "text", "accent", "accentText", "highlight"):
            if key in config:
                self.assertRegex(config[key], r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$", key)
        for key in ("overlayOpacity", "accentOpacity"):
            if key in config:
                self.assertTrue(0 <= config[key] <= 1, key)
        if "photo" in config:
            self.assertIsInstance(config["photo"], bool)

    def test_sponsors_json(self):
        sponsors = self.load("sponsors.json")
        self.assertIsInstance(sponsors, list)
        for s in sponsors:
            self.assertTrue({"text", "logo", "news"} & s.keys(), s)
            if "news" in s:
                self.assertIn("{titel}", s["news"])
            if "logo" in s:
                self.assertTrue(os.path.exists(os.path.join(self.WEB, s["logo"])), s["logo"])
            for key in {"from", "until"} & s.keys():
                self.assertRegex(s[key], r"^\d{4}-\d\d-\d\d$")
                datetime.date.fromisoformat(s[key])
            if {"from", "until"} <= s.keys():
                self.assertLessEqual(s["from"], s["until"], s)


if __name__ == "__main__":
    unittest.main()
