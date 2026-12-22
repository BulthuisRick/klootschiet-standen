"""Runs docs/index.html (the page to manage ads) in headless Chrome against a fake GitHub API.

Runs in real time: Chrome's virtual time can run out while an image is still being decoded.
"""
import base64
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_page  # noqa: E402

REPO = "/repos/BulthuisRick/klootschiet-standen"
JANSEN = {"logo": "logos/jansen.png", "text": "Jansen", "from": "2026-01-01", "until": "2099-05-01"}
NEWS = {"news": "Nieuws: {titel}", "count": 1}

LOGIN = 'localStorage.setItem("klootschiet-standen-token", "geheim");'
WHEN_READY = """
const ready = setInterval(() => {
  if (!document.querySelector("#list li") || document.getElementById("add").disabled) return;
  clearInterval(ready);
  %s
}, 100);
"""
ADD = WHEN_READY % """
  const file = new File([Uint8Array.from(atob("%s"), c => c.charCodeAt(0))], "x.png", { type: "image/png" });
  const transfer = new DataTransfer();
  transfer.items.add(file);
  document.getElementById("image").files = transfer.files;
  document.getElementById("text").value = "Café <Bal>";
  document.getElementById("add").click();
""" % base64.b64encode(test_page.PNG).decode()


# Sends the page to the test once it shows the text and is no longer busy, or after 20 seconds.
REPORT = """
const started = Date.now();
const report = setInterval(() => {
  const idle = !document.getElementById("add").disabled || !document.getElementById("cancel").hidden;
  if (!(idle && document.body.innerText.includes(%s)) && Date.now() - started < 20000) return;
  clearInterval(report);
  fetch("/done", { method: "POST", body: JSON.stringify(document.documentElement.outerHTML) });
}, 50);
"""


def click(selector, times):
    return WHEN_READY % f"for (let i = 0; i < {times}; i++) document.querySelector('{selector}').click();"


class FakeGitHub:
    def __init__(self):
        self.sponsors = [NEWS, JANSEN]
        self.conclusion = "success"
        self.open_pulls = []
        self.opened_elsewhere = []
        self.calls = []
        self.tokens = set()
        self.tree = None
        self.pull = None
        self.merged = False

    def requests(self, method, start):
        return [body for m, path, body in self.calls if m == method and path.startswith(start)]

    def answer(self, method, path, body):
        self.calls.append((method, path, body))
        route = (method, path.split("?")[0])
        if route == ("GET", "/contents/web/sponsors.json"):
            return self.sponsors
        if route == ("POST", "/git/trees"):
            self.tree = body["tree"]
        if route == ("POST", "/pulls"):
            self.pull = self.make_pull(body["title"], body["head"])
            return self.pull
        if method == "PUT":
            self.merged = True
            if self.tree:
                self.sponsors = json.loads(self.tree[0]["content"])
        if route == ("GET", "/pulls"):
            answer, self.open_pulls = self.open_pulls, self.open_pulls + self.opened_elsewhere
            return answer
        if method == "GET" and path.startswith("/pulls/"):
            return {"merged": self.merged, "state": "open"}
        if route == ("GET", "/actions/runs"):
            return {"workflow_runs": [{"status": "completed", "conclusion": self.conclusion}]}
        return {"sha": "abc", "object": {"sha": "abc"}, "tree": {"sha": "abc"}}

    @staticmethod
    def make_pull(title, branch, repo="BulthuisRick/klootschiet-standen"):
        return {"number": 7, "title": title, "html_url": "https://github.com/x",
                "head": {"sha": "abc", "ref": branch, "repo": {"full_name": repo}}}


@unittest.skipUnless(test_page.BROWSER or os.environ.get("CI"), "geen Chrome, Chromium of Edge gevonden (zet CHROME)")
class UploadPageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.github = github = FakeGitHub()
        self.files = files = {}
        self.dom = ""
        self.done = threading.Event()
        test = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                if self.path == "/done":
                    test.dom = body
                    test.done.set()
                    data, mime = "", "text/plain"
                elif self.path.startswith(REPO):
                    github.tokens.add(self.headers["Authorization"])
                    data, mime = json.dumps(github.answer(self.command, self.path[len(REPO):], body)), "application/json"
                elif self.path in files:
                    data, mime = files[self.path], "text/javascript" if self.path.endswith(".js") else "text/html"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mime + "; charset=utf-8")
                self.end_headers()
                self.wfile.write(data.encode())

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def page(self, until, script="", login=True):
        url = f"http://127.0.0.1:{self.httpd.server_port}"
        for name in ("index.html", "app.js"):
            with open(os.path.join(test_page.ROOT, "docs", name), encoding="utf-8") as f:
                self.files["/" + name] = f.read().replace("https://api.github.com", url).replace(
                    "POLL_SECONDS = 10", "POLL_SECONDS = 0.1")
        self.files["/index.html"] = self.files["/index.html"].replace(
            '<script src="app.js">', '<script src="before.js"></script><script src="app.js">').replace(
            "</body>", '<script src="after.js"></script></body>')
        self.files["/before.js"] = LOGIN if login else ""
        self.files["/after.js"] = script + REPORT % json.dumps(until)
        cmd = [test_page.BROWSER, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--remote-debugging-port=0", f"--user-data-dir={tempfile.mkdtemp(dir=self.tmp)}", url + "/index.html"]
        if sys.platform.startswith("linux"):
            cmd.insert(1, "--no-sandbox")
        with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as chrome:
            try:
                self.assertTrue(self.done.wait(60), "Chrome heeft de pagina niet teruggestuurd")
            finally:
                chrome.kill()
        return self.dom

    def test_without_token_only_the_setup_is_shown(self):
        dom = self.page("Eenmalig instellen", login=False)
        self.assertIn('<section id="login">', dom)
        self.assertIn('<div id="app" hidden="">', dom)
        self.assertEqual(self.github.calls, [])

    def test_login_keeps_the_token_and_opens_the_page(self):
        dom = self.page("Jansen", """
          document.getElementById("token").value = " geheim ";
          document.querySelector("#loginForm button").click();""", login=False)
        self.assertIn('<section id="login" hidden="">', dom)
        self.assertIn("Jansen", dom)
        self.assertEqual(self.github.tokens, {"Bearer geheim"})

    def test_add(self):
        dom = self.page("Klaar!", ADD)
        self.assertIn("Klaar!", dom)
        added = self.github.sponsors[-1]
        today = datetime.date.today()
        self.assertEqual(self.github.sponsors[:-1], [NEWS, JANSEN])
        self.assertEqual((added["text"], added["from"]), ("Café <Bal>", today.isoformat()))
        self.assertIn((datetime.date.fromisoformat(added["until"]) - today).days, (365, 366))
        self.assertRegex(added["logo"], r"^logos/cafe-bal-\d+\.png$")
        self.assertEqual(self.github.tree[1]["path"], "web/" + added["logo"])
        blob = self.github.requests("POST", "/git/blobs")[0]
        self.assertTrue(base64.b64decode(blob["content"]).startswith(b"\x89PNG"))
        self.assertIn("Café &lt;Bal&gt;", dom)

    def test_remove_also_deletes_the_image(self):
        self.assertIn("Klaar!", self.page("Klaar!", click("#list .plain", 2)))
        self.assertEqual(self.github.sponsors, [NEWS])
        self.assertEqual((self.github.tree[1]["path"], self.github.tree[1]["sha"]), ("web/logos/jansen.png", None))

    def test_remove_asks_first(self):
        self.assertIn("Zeker weten?", self.page("Zeker weten?", click("#list .plain", 1)))
        self.assertIsNone(self.github.pull)

    def test_extend_by_a_year(self):
        self.assertIn("Klaar!", self.page("Klaar!", click("#list .extend", 2)))
        self.assertEqual(self.github.sponsors, [NEWS, {**JANSEN, "until": "2100-05-01"}])

    def test_add_without_end_date(self):
        script = ADD.replace('document.getElementById("add").click();',
                             'document.getElementById("noEnd").click(); document.getElementById("add").click();')
        self.assertIn("Klaar!", self.page("Klaar!", script))
        self.assertEqual(self.github.sponsors[-1]["from"], datetime.date.today().isoformat())
        self.assertNotIn("until", self.github.sponsors[-1])

    def test_remove_the_end_date(self):
        script = WHEN_READY % """
          const button = document.querySelector("#list .extend");
          button.click();
          document.querySelector("#list input[type=checkbox]").click();
          button.click();"""
        self.assertIn("Klaar!", self.page("Klaar!", script))
        self.assertEqual(self.github.sponsors[1], {k: v for k, v in JANSEN.items() if k != "until"})

    def test_failed_check_is_not_merged(self):
        self.github.conclusion = "failure"
        dom = self.page("De controle is mislukt.", click("#list .extend", 2))
        self.assertIn("De controle is mislukt.", dom)
        self.assertFalse(self.github.merged)

    def test_cancel_after_a_failed_check(self):
        self.github.conclusion = "failure"
        dom = self.page("De wijziging is geannuleerd.", click("#list .extend", 2) + """
          const failed = setInterval(() => {
            const cancel = document.getElementById("cancel");
            if (cancel.hidden) return;
            clearInterval(failed);
            cancel.click();
          }, 100);""")
        self.assertIn("De wijziging is geannuleerd.", dom)
        self.assertEqual(self.github.requests("PATCH", "/pulls/7"), [{"state": "closed"}])
        self.assertEqual(len(self.github.requests("DELETE", "/git/refs/heads/reclame-op-tv-")), 1)
        self.assertIn('<button id="add">', dom, "the page is usable again")

    def test_continues_with_an_unfinished_change(self):
        self.github.open_pulls = [FakeGitHub.make_pull("Oud", "reclame-op-tv-1")]
        self.assertIn("Klaar!", self.page("Klaar!"))
        self.assertTrue(self.github.merged)

    def test_waits_for_a_change_made_on_another_device(self):
        self.github.opened_elsewhere = [FakeGitHub.make_pull("Telefoon", "reclame-op-tv-1")]
        self.assertIn("Er loopt nog een andere wijziging.", self.page("Er loopt nog een andere wijziging.", ADD))
        self.assertIsNone(self.github.pull)

    def test_never_merges_a_pull_request_from_a_fork(self):
        self.github.open_pulls = [FakeGitHub.make_pull("Vreemd", "reclame-op-tv-1", repo="iemand/klootschiet-standen")]
        self.page("Jansen")
        self.assertFalse(self.github.merged)


if __name__ == "__main__":
    unittest.main()
