"""A stand-in for nkbuitslagen.nl, so the tests never touch the internet."""
import datetime
import html
import json

import server

MONTH_NAMES = {i: m for m, i in server.MONTHS.items()}


def site_date(date):
    return f"{date.day} {MONTH_NAMES[date.month]} {date.year}"


def days(n):
    return datetime.date.today() + datetime.timedelta(days=n)


def row(pos, team, points, w30=0, w21=0, l12=0, l03=0):
    return [pos, team, w30 + w21 + l12 + l03, points, w30, w21, l12, l03]


def match(date, home, away, home_score=0, away_score=0):
    return [1, site_date(date), home, away, home_score, away_score]


class FakeSite:
    """Answers server.http(url, data) like the real site: standings pages, then the AJAX calls."""

    def __init__(self, nonce="abc123"):
        self.nonce = nonce
        self.competitions = {}
        self.calls = []

    def add(self, group, title, rows, program=(), season="2026"):
        competition = str(len(self.competitions) + 1)
        self.competitions[competition] = {
            "group": group, "title": title, "rows": rows, "program": program, "season": season,
        }
        return competition

    def page(self, group):
        tables = "".join(
            f'<p class="wp-block-paragraph">{html.escape(c["title"])}'
            f'<div class="rcm-table rcm-states-table"><form>'
            f'<input type="hidden" name="action" value="rcm_get_states_table">'
            f'<input type="hidden" name="season" value="{c["season"]}">'
            f'<input type="hidden" name="competition" value="{key}">'
            f'</form></div></p>'
            for key, c in self.competitions.items() if c["group"] == group
        )
        script = f'<script>var rcm = {{"ajax_url":"x","nonce":"{self.nonce}"}};</script>' if self.nonce else ""
        return f"<html><head>{script}</head><body>{tables}</body></html>"

    def __call__(self, url, data=None):
        self.calls.append((url, data))
        if data is None:
            group = {page_url: g for g, page_url in server.PAGES}[url]
            return self.page(group)
        assert data["nonce"] == self.nonce
        c = self.competitions[data["competition"]]
        if data["action"] == "rcm_get_states_table":
            return json.dumps({"data": c["rows"]})
        if data["action"] == "rcm_get_program_table":
            if isinstance(c["program"], Exception):
                raise c["program"]
            return json.dumps({"data": list(c["program"])})
        raise AssertionError(f"Onbekende actie {data['action']}")
