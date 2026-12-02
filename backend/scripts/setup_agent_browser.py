"""Set up the agent browser (once).

    cd backend && python scripts/setup_agent_browser.py
    docker compose --profile browser up -d --build

Saves a random BROWSER_VIEW_PASSWORD in the root .env (the live view asks for it; JobDots fills
it in for you). Nothing secret is printed. Run again with --new to change it.
"""
import os
import secrets
import sys

import _hostenv

_hostenv.load()


def main() -> int:
    if os.environ.get("BROWSER_VIEW_PASSWORD") and "--new" not in sys.argv:
        print("The agent browser is already set up. Start it: docker compose --profile browser up -d --build")
        return 0
    _hostenv.set_env("BROWSER_VIEW_PASSWORD", secrets.token_urlsafe(6)[:8])   # VNC uses 8 characters
    print("Saved BROWSER_VIEW_PASSWORD in .env. Now: docker compose --profile browser up -d --build "
          "(and docker compose up -d api worker so they see it).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
