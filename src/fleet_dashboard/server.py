"""HTTP server. Security model (each point has a test in tests/test_server.py):

* binds 127.0.0.1 only;
* every request needs a random per-install token, delivered once as an HttpOnly SameSite=Strict cookie
  (opened via ``/?t=<token>``), so another local user or a web page cannot read your repo list;
* the ``Host`` header must be the loopback address (blocks DNS-rebinding);
* POST needs a custom ``X-Fleet: 1`` header (a cross-site form cannot set it) and a size-capped JSON body;
* actions are a fixed allowlist; repositories are looked up by id from the configured roots, never by path;
* file contents come from ``git show HEAD:<path>`` with ``..`` and absolute paths rejected;
* pull is fast-forward only and refused when the tree is dirty or ahead.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from repo_fleet import core

HERE = Path(__file__).resolve().parent
FLEET_SUBS = ("status", "pull", "bundle", "verify", "all")


def redact(url: str) -> str:
    """Strip ``user:token@`` credentials from a remote URL before it reaches the browser."""
    return re.sub(r"//[^/@]+@", "//", url)


def github_url(url: str) -> str | None:
    m = re.match(r"https://github\.com/([^/]+)/([^/.]+)(\.git)?$", redact(url.strip()))
    return f"https://github.com/{m.group(1)}/{m.group(2)}" if m else None


def load_or_create_token(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_urlsafe(24))
        path.chmod(0o600)
    return path.read_text().strip()


class App:
    """State shared by all requests: config, scan cache, background jobs."""

    def __init__(self, cfg: core.Config, config_path: str, token: str, port: int):
        self.cfg, self.config_path, self.token, self.port = cfg, config_path, token, port
        self.cache = {"t": 0.0, "repos": []}
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}

    # -- scanning -----------------------------------------------------------------------
    def scan_one(self, r: core.Repo) -> dict:
        p = r.path
        d = {"id": f"{r.cls}/{r.name}", "cls": r.cls, "name": r.name, "path": p,
             "pull_only": r.pull_only, "local_only": r.local_only}
        d["empty"] = not core.has_commits(p)
        d["branch"] = core.git(p, "branch", "--show-current")[1] or "(detached)"
        i = core.info(p)
        d.update(dirty=i["dirty"], ahead=i["ahead"], behind=i["behind"])
        rc, rem = core.git(p, "remote", "get-url", "origin")
        d["remote"] = redact(rem) if rc == 0 else None
        d["github"] = github_url(d["remote"]) if d["remote"] else None
        d.update(last_ts=0, last_msg="", commits=0, branches=0)
        if not d["empty"]:
            rc, o = core.git(p, "log", "-1", "--format=%ct%x09%s")
            if rc == 0 and o:
                t, _, msg = o.partition("\t")
                d["last_ts"], d["last_msg"] = int(t), msg
            d["commits"] = int(core.git(p, "rev-list", "--count", "HEAD")[1] or 0)
            d["branches"] = len(core.git(p, "for-each-ref", "--format=x", "refs/heads", "refs/remotes")[1].split())
        kb = 0
        for line in core.git(p, "count-objects", "-v")[1].splitlines():
            k, _, v = line.partition(":")
            if k in ("size", "size-pack"):
                kb += int(v)
        d["size_kb"] = kb
        bucket = "private" if r.name in self.cfg.private else r.cls
        bundle = self.cfg.backup_dir / bucket / f"{r.name}.bundle"
        d["bundle_ts"] = int(bundle.stat().st_mtime) if bundle.exists() else None
        d["on_share"] = any(Path(x.target, bucket, f"{r.name}.bundle").exists()
                            for x in self.cfg.destinations if not x.is_remote)
        d["attention"] = [f.split()[0].lower().rstrip("(0123456789)") for f in core.attention_flags(r, i)]
        return d

    def scan(self, force: bool = False) -> dict:
        with self.lock:
            if not force and time.time() - self.cache["t"] < 20 and self.cache["repos"]:
                return self.cache
            repos = core.discover(self.cfg)
            with ThreadPoolExecutor(8) as ex:
                self.cache.update(t=time.time(), repos=list(ex.map(self.scan_one, repos)))
            return self.cache

    def classes(self) -> list[dict]:
        return [{"id": r.cls, "label": r.cls, "pull_only": r.pull_only} for r in self.cfg.roots]

    def find(self, rid: str) -> dict | None:
        return next((d for d in self.scan()["repos"] if d["id"] == rid), None)

    def detail(self, d: dict) -> dict:
        p, out = d["path"], dict(d)
        if d["empty"]:
            return {**out, "readme": "(empty repository)", "commits_list": [], "tree": [], "branches_list": []}
        readme = ""
        for n in ("README.md", "README.rst", "README.txt", "README"):
            rc, o = core.git(p, "show", f"HEAD:{n}")
            if rc == 0:
                readme = o[:12000]
                break
        rc, o = core.git(p, "log", "-40", "--format=%h%x09%ct%x09%an%x09%s")
        commits = [dict(zip(("h", "ts", "a", "s"), ln.split("\t", 3))) for ln in o.splitlines() if ln.count("\t") >= 3]
        tree = core.git(p, "ls-tree", "-r", "--name-only", "HEAD", timeout=30)[1].splitlines()[:3000]
        rc, o = core.git(p, "for-each-ref", "--sort=-committerdate", "--count=60",
                         "--format=%(refname:short)\t%(committerdate:unix)", "refs/heads", "refs/remotes")
        brs = [dict(zip(("n", "ts"), (ln.split("\t") + [""])[:2])) for ln in o.splitlines()]
        return {**out, "readme": readme, "commits_list": commits, "tree": tree, "branches_list": brs}

    # -- jobs & actions -----------------------------------------------------------------
    def start_job(self, label: str, cmd: list[str], timeout: int = 900) -> str:
        jid = secrets.token_hex(4)
        self.jobs[jid] = {"label": label, "done": False, "rc": None, "out": "", "t": time.time()}

        def go():
            rc, o = core.sh(cmd, timeout=timeout)
            self.jobs[jid].update(done=True, rc=rc, out=o[-20000:])
            self.cache["t"] = 0
        threading.Thread(target=go, daemon=True).start()
        return jid

    def action(self, a: dict) -> dict:
        t = a.get("action")
        if t in ("open-folder", "open-terminal", "open-github", "fetch", "pull"):
            d = self.find(a.get("repo", ""))
            if not d:
                return {"error": "unknown repo"}
            p = d["path"]
            if t == "open-folder":
                subprocess.Popen(["xdg-open", p], start_new_session=True)
                return {"ok": True}
            if t == "open-terminal":
                subprocess.Popen(["x-terminal-emulator", "--working-directory", p], start_new_session=True)
                return {"ok": True}
            if t == "open-github":
                if not d["github"]:
                    return {"error": "no GitHub remote"}
                subprocess.Popen(["xdg-open", d["github"]], start_new_session=True)
                return {"ok": True}
            if not d["remote"]:
                return {"error": "no remote"}
            if t == "fetch":
                return {"job": self.start_job(f"fetch {d['id']}", ["git", "-C", p, "fetch", "origin", "--prune"], 180)}
            if d["dirty"] or d["ahead"]:
                return {"error": "refusing to pull: repo has local changes or unpushed commits"}
            return {"job": self.start_job(f"pull {d['id']}", ["git", "-C", p, "merge", "--ff-only", "-q", "@{u}"])}
        if t == "fleet":
            sub = a.get("sub")
            if sub not in FLEET_SUBS:
                return {"error": "bad subcommand"}
            return {"job": self.start_job(f"repo-fleet {sub}",
                                          [sys.executable, "-m", "repo_fleet", "-c", self.config_path, sub], 1800)}
        return {"error": "unknown action"}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "FleetDashboard"

        def log_message(self, *a):  # keep stdout quiet
            pass

        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") in (f"127.0.0.1:{app.port}", f"localhost:{app.port}")

        def _auth(self) -> bool:
            cookies = [c.strip() for c in self.headers.get("Cookie", "").split(";")]
            return any(secrets.compare_digest(c, f"fleet={app.token}") for c in cookies)

        def _send(self, code, body, ctype="application/json", extra=None):
            raw = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "bad host"})
            u, q = urlparse(self.path), parse_qs(urlparse(self.path).query)
            if u.path == "/" and secrets.compare_digest(q.get("t", [""])[0], app.token):
                return self._send(302, b"", "text/plain", {
                    "Location": "/", "Set-Cookie": f"fleet={app.token}; HttpOnly; SameSite=Strict; Path=/"})
            if not self._auth():
                return self._send(401, "Open the dashboard with the URL printed at startup.", "text/plain")
            try:
                if u.path in ("/", "/index.html"):
                    return self._send(200, (HERE / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
                if u.path == "/api/repos":
                    c = app.scan(force=q.get("refresh") == ["1"])
                    return self._send(200, {"repos": c["repos"], "classes": app.classes(), "now": time.time()})
                if u.path == "/api/repo":
                    d = app.find(q.get("id", [""])[0])
                    return self._send(200, app.detail(d)) if d else self._send(404, {"error": "unknown"})
                if u.path == "/api/file":
                    d, path = app.find(q.get("id", [""])[0]), q.get("path", [""])[0]
                    if not d or path.startswith("/") or ".." in path.split("/"):
                        return self._send(404, {"error": "bad path"})
                    rc, o = core.git(d["path"], "show", f"HEAD:{path}", strip=False)
                    if rc != 0:
                        return self._send(404, {"error": "not found"})
                    binary = "\x00" in o[:4000]
                    return self._send(200, {"path": path, "binary": binary, "text": "" if binary else o[:200000],
                                            "truncated": len(o) > 200000})
                if u.path.startswith("/api/job/"):
                    j = app.jobs.get(u.path.rsplit("/", 1)[1])
                    return self._send(200, j) if j else self._send(404, {"error": "no job"})
                return self._send(404, {"error": "not found"})
            except Exception as e:  # never leak a traceback to the browser
                return self._send(500, {"error": type(e).__name__})

        def do_POST(self):
            if not (self._host_ok() and self._auth() and self.headers.get("X-Fleet") == "1"):
                return self._send(403, {"error": "forbidden"})
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n > 20000:
                return self._send(413, {"error": "too large"})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            if urlparse(self.path).path != "/api/action":
                return self._send(404, {"error": "not found"})
            return self._send(200, app.action(body))

    return Handler


def make_server(cfg: core.Config, config_path: str, port: int, token: str) -> ThreadingHTTPServer:
    """``port`` must be the real port (the Host-header check compares against it)."""
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(App(cfg, config_path, token, port)))
