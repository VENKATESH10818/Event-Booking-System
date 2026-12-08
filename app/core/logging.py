"""Application logging configuration."""

import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    """Configure root application logging without exposing sensitive payloads."""
    resolved_level = getattr(logging, level.upper(), logging.INFO)
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s %(levelname)s [%(name)s] %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S%z",
            )
        )
        root.addHandler(handler)
    root.setLevel(resolved_level)
