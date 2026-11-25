"""``python -m fleet_dashboard [-c config.toml] [--port 8777]``: start the dashboard and print its URL."""
import argparse
import os
import sys
from pathlib import Path

from repo_fleet import core
from repo_fleet.cli import DEFAULT_CONFIG

from .server import load_or_create_token, make_server


def main() -> int:
    ap = argparse.ArgumentParser(prog="fleet-dashboard")
    ap.add_argument("-c", "--config", default=os.environ.get("REPO_FLEET_CONFIG", DEFAULT_CONFIG))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FLEET_DASHBOARD_PORT", "8777")))
    a = ap.parse_args()
    try:
        cfg = core.load_config(a.config)
    except (OSError, ValueError, KeyError) as e:
        print(f"config error ({a.config}): {e}", file=sys.stderr)
        return 2
    token = load_or_create_token(Path(os.path.expanduser("~/.cache/fleet-dashboard/token")))
    srv = make_server(cfg, a.config, a.port, token)
    print(f"Repo Fleet Dashboard: http://127.0.0.1:{a.port}/?t={token}   (Ctrl-C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
