#!/usr/bin/env python3
"""Create a throwaway fleet of fictional repositories so the dashboard can be tried (and screenshotted)
without touching real work.   usage: make_demo_fleet.py <dir>   -> writes <dir>/config.toml"""
import os
import random
import subprocess
import sys
import time
from pathlib import Path

ENV = dict(os.environ, GIT_AUTHOR_NAME="Demo", GIT_AUTHOR_EMAIL="demo@example.com",
           GIT_COMMITTER_NAME="Demo", GIT_COMMITTER_EMAIL="demo@example.com")
SPEC = {  # class -> [(repo, commits, days since last commit, dirty files)]
    "work": [("billing-service", 140, 1, 0), ("auth-gateway", 96, 3, 2), ("report-builder", 61, 12, 0),
             ("inventory-sync", 44, 40, 1), ("ops-runbooks", 28, 2, 0), ("admin-ui", 120, 5, 0)],
    "oss": [("tiny-parser", 210, 8, 0), ("cli-toolkit", 75, 60, 0), ("docs-site", 38, 19, 0), ("benchmarks", 22, 200, 0)],
    "vendor": [("partner-sdk", 55, 30, 0), ("payments-client", 33, 90, 0)],
    "scratch": [("notes", 12, 1, 3), ("experiments", 9, 120, 0), ("one-off-scripts", 5, 330, 0)],
}


def git(cwd, *a, **kw):
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, env={**ENV, **kw})


def main(base: Path) -> None:
    random.seed(7)
    base.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    for cls, repos in SPEC.items():
        for name, commits, days, dirty in repos:
            p = base / "src" / cls / name
            p.mkdir(parents=True)
            git(p, "init", "-q", "-b", "main")
            (p / "README.md").write_text(f"# {name}\n\nA fictional {cls} project used for the demo.\n")
            for i in range(commits):
                (p / f"f{i % 9}.txt").write_text(f"{i}\n")
                ts = now - int((days + (commits - i) * 1.3) * 86400)
                date = {"GIT_AUTHOR_DATE": f"{ts} +0000", "GIT_COMMITTER_DATE": f"{ts} +0000"}
                git(p, "add", "-A", **date)
                git(p, "commit", "-qm", random.choice(["fix edge case", "add tests", "refactor", "docs", "bump deps", "handle retries"]), **date)
            if cls != "scratch":     # fictional remote so the demo isn't a wall of "no remote"
                git(p, "remote", "add", "origin", f"https://github.com/example-org/{name}.git")
            for i in range(dirty):
                (p / f"wip{i}.txt").write_text("wip")
    (base / "config.toml").write_text(f'''state_dir = "{base}/state"
[[root]]
class = "work"
path = "{base}/src/work"
[[root]]
class = "oss"
path = "{base}/src/oss"
[[root]]
class = "vendor"
path = "{base}/src/vendor"
pull_only = true
[[root]]
class = "scratch"
path = "{base}/src/scratch"
local_only = true
[backup]
dir = "{base}/backups"
min_copies = 1
''')
    print(base / "config.toml")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
