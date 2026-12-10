"""Local dashboard preview against the configured database, for checking pages before deploying.

Uses DATABASE_URL_READONLY if set; otherwise (local preview only) the worker's DATABASE_URL, read
in-process from .env and never printed. The dashboard only issues SELECTs either way.
"""

import os
import sys

from dotenv import dotenv_values

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
vals = dotenv_values(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
if not (os.environ.get("DATABASE_URL_READONLY") or vals.get("DATABASE_URL_READONLY")):
    os.environ["DATABASE_URL_READONLY"] = vals.get("DATABASE_URL") or "sqlite://"

import uvicorn  # noqa: E402

uvicorn.run("anchorline.web.app:app", host="127.0.0.1", port=int(os.environ.get("PORT", "8765")), log_level="warning")
