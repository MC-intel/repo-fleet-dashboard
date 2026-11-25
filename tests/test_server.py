import http.client
import json
import os
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from repo_fleet import core
from fleet_dashboard import server as srv


def g(cwd, *a):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, text=True, env=env).stdout


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        r = cls.tmp / "work" / "demo"
        r.mkdir(parents=True)
        g(r, "init", "-q", "-b", "main")
        (r / "README.md").write_text("# demo\n")
        (r / "secret.bin").write_bytes(b"\x00\x01")
        g(r, "add", "-A")
        g(r, "commit", "-qm", "first")
        g(r, "remote", "add", "origin", "https://user:ghp_TOKEN123@github.com/acme/demo.git")
        cfg = core.Config(roots=[core.Root("work", cls.tmp / "work")], backup_dir=cls.tmp / "bk", state_dir=cls.tmp / "st")
        cls.port, cls.token = free_port(), "tok-" + "x" * 20
        cls.httpd = srv.make_server(cfg, "unused.toml", cls.port, cls.token)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        subprocess.run(["rm", "-rf", str(cls.tmp)])

    def req(self, method, path, headers=None, body=None, host=None, cookie=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        h = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        if cookie:
            h["Cookie"] = f"fleet={self.token}"
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        data = r.read()
        return r.status, data

    # --- auth
    def test_requires_cookie(self):
        self.assertEqual(self.req("GET", "/api/repos", cookie=False)[0], 401)

    def test_token_url_sets_httponly_samesite_cookie(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        c.request("GET", f"/?t={self.token}", headers={"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        self.assertEqual(r.status, 302)
        cookie = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_wrong_token_rejected(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        c.request("GET", "/?t=nope", headers={"Host": f"127.0.0.1:{self.port}"})
        self.assertEqual(c.getresponse().status, 401)

    def test_dns_rebinding_host_rejected(self):
        self.assertEqual(self.req("GET", "/api/repos", host="evil.example.com")[0], 403)

    # --- data
    def test_repo_list_redacts_credentials(self):
        st, data = self.req("GET", "/api/repos")
        self.assertEqual(st, 200)
        self.assertNotIn(b"ghp_TOKEN123", data)
        repo = json.loads(data)["repos"][0]
        self.assertEqual(repo["github"], "https://github.com/acme/demo")

    def test_file_read_and_traversal_blocked(self):
        rid = "work/demo"
        st, data = self.req("GET", f"/api/file?id={rid}&path=README.md")
        self.assertEqual((st, json.loads(data)["text"]), (200, "# demo\n"))
        for bad in ("../x", "/etc/passwd", "a/../../x"):
            self.assertEqual(self.req("GET", f"/api/file?id={rid}&path={bad}")[0], 404, bad)
        self.assertTrue(json.loads(self.req("GET", f"/api/file?id={rid}&path=secret.bin")[1])["binary"])

    def test_unknown_repo(self):
        self.assertEqual(self.req("GET", "/api/repo?id=../../etc")[0], 404)

    # --- actions
    def test_post_needs_custom_header(self):
        self.assertEqual(self.req("POST", "/api/action", body={"action": "fleet", "sub": "status"})[0], 403)

    def test_unknown_action_and_bad_subcommand(self):
        h = {"X-Fleet": "1"}
        self.assertEqual(json.loads(self.req("POST", "/api/action", h, {"action": "rm-rf"})[1])["error"], "unknown action")
        self.assertEqual(json.loads(self.req("POST", "/api/action", h, {"action": "fleet", "sub": "x; ls"})[1])["error"], "bad subcommand")

    def test_pull_refused_when_dirty(self):
        (self.tmp / "work" / "demo" / "README.md").write_text("changed")
        self.req("GET", "/api/repos?refresh=1")
        out = json.loads(self.req("POST", "/api/action", {"X-Fleet": "1"}, {"action": "pull", "repo": "work/demo"})[1])
        self.assertIn("refusing to pull", out["error"])
        g(self.tmp / "work" / "demo", "checkout", "--", "README.md")

    def test_oversized_body_rejected(self):
        self.assertEqual(self.req("POST", "/api/action", {"X-Fleet": "1"}, {"pad": "x" * 30000})[0], 413)


if __name__ == "__main__":
    unittest.main()
