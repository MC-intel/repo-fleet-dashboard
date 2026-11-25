# fleet-dashboard

A local web dashboard for a [`repo-fleet`](https://github.com/MC-intel/repo-fleet) configuration: see every repository you manage at a
glance, drill into one, and run the safe operations without leaving the browser. No build step, no
third-party packages (Python standard library + one 30 KB HTML file).

This began as a desktop tool I used to look at my own ~110 repositories, and the bugs I hit using it (unreadable
tile labels, a refresh that erased what I was typing) are written up in [docs/FIELD-NOTES.md](docs/FIELD-NOTES.md).

| Map | Repos table |
|---|---|
| ![treemap of 15 demo repositories sized by commit count and coloured by class](docs/map.png) | ![sortable table with status chips](docs/repos.png) |

* **Map** – squarified treemap. Size by commits, disk or equal; colour by class or by freshness. Glyphs mark
  uncommitted changes, unpushed/behind commits and missing remotes.
* **Repos** – the same data as a sortable, filterable table (this is also the accessible, non-visual view).
* **Drawer** – README, last 40 commits, branches and a file browser that reads straight from git
  (`git show HEAD:path`). Actions: fetch, fast-forward pull, open folder/terminal/GitHub, and "Sync all"
  (`repo-fleet all`) with live job output.

## Try it in 30 seconds

```sh
 pip install git+https://github.com/MC-intel/repo-fleet .   # or: export PYTHONPATH=src:../repo-fleet/src
python3 examples/make_demo_fleet.py /tmp/demo    # 15 fictional repos
python3 -m fleet_dashboard -c /tmp/demo/config.toml
# open the URL it prints (it contains the one-time token)
```

## Security model

The dashboard can run `git pull`, so it is built like a small privileged service even though it is local.
Every rule below has a test in [`tests/test_server.py`](tests/test_server.py).

| Threat | Mitigation |
|---|---|
| Other machines / networks | Binds `127.0.0.1` only |
| Other local users or random web pages reading your repo list | Per-install random token → `HttpOnly; SameSite=Strict` cookie; constant-time compare |
| DNS rebinding | `Host` header must be the loopback address |
| Cross-site form POST (CSRF) | POST requires custom `X-Fleet: 1` header; body capped at 20 KB |
| Arbitrary command execution | Fixed action allowlist; repos addressed by id from the config, never by path; sub-commands validated |
| Path traversal in the file viewer | `..` and absolute paths rejected; contents only via `git show HEAD:<path>` |
| Credential leakage | `user:token@` is stripped from remote URLs before they reach the browser |
| Data loss | Pull is `--ff-only` and refused when the tree is dirty or the branch is ahead; there is no push, reset or delete action |
| XSS | Everything interpolated into HTML goes through an escaper; CSP limits sources |

## Design notes

* **Colour.** Four categorical hues, assigned to classes in config order (never cycled; a fifth class reuses
  slot 4 and is distinguished by its label). Light and dark themes are separate selected steps, and every
  tile has a text label, so identity is never carried by colour alone. Tile text colour is chosen by
  contrast ratio against the tile.
* **State lives in git.** The server holds only a 20-second scan cache; nothing is persisted.
* **Testing.** The tests start a real server on a free port and talk HTTP to it, against temporary git repos.

```sh
PYTHONPATH=src:../repo-fleet/src python3 -m unittest discover -s tests    # 11 tests
```
