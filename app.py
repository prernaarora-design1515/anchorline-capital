"""Vercel entrypoint (zero-config FastAPI detection looks for `app` in a root app.py)."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from anchorline.web.app import app  # noqa: E402

__all__ = ["app"]
