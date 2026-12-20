"""python -m app.jobs close   — задача для cron (00:05 UTC каждый день)."""
import json, sys

from .db import SessionLocal
from .rounds import close_due

if __name__ == "__main__":
    if sys.argv[1:] == ["close"]:
        with SessionLocal() as db:
            print(json.dumps(close_due(db)))
    else:
        sys.exit("usage: python -m app.jobs close")
