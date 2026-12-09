"""Structured JSON logging. Secrets are masked before anything is written."""

from __future__ import annotations

import logging
import re
import sys

import structlog

_SECRET_KEY_HINTS = ("secret", "password", "api_key", "token", "authorization", "database_url")
# Mask credentials embedded in URLs: scheme://user:pass@host
_URL_CRED = re.compile(r"(\w+://[^:/\s]+:)([^@\s]+)(@)")


def _mask(_, __, event_dict: dict) -> dict:
    for k in list(event_dict):
        if any(h in k.lower() for h in _SECRET_KEY_HINTS):
            event_dict[k] = "***"
        elif isinstance(event_dict[k], str):
            event_dict[k] = _URL_CRED.sub(r"\1***\3", event_dict[k])
    return event_dict


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(stream=sys.stdout, level=level.upper(), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _mask,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level.upper())),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str = "anchorline"):
    return structlog.get_logger(name)
