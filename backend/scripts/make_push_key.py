"""Turn on browser notifications (web push) for JobDots (once).

    cd backend && python scripts/make_push_key.py
    docker compose up -d --build api worker

Makes a VAPID key pair and saves the private key as VAPID_PRIVATE_KEY in the root .env (the
public key is derived from it). Nothing secret is printed. Run again with --new to replace the
key; every browser then has to turn notifications on again.
"""
import os
import sys

import _hostenv

_hostenv.load()


def main() -> int:
    from app.services.web_push import new_private_key
    if os.environ.get("VAPID_PRIVATE_KEY") and "--new" not in sys.argv:
        print("A push key is already in .env. Use --new to replace it (browsers must then turn notifications on again).")
        return 0
    _hostenv.set_env("VAPID_PRIVATE_KEY", new_private_key())
    print("Push key saved in .env as VAPID_PRIVATE_KEY. Now: docker compose up -d --build api worker, "
          "then Integrations -> Notifications -> Turn on.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
