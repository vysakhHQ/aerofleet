"""Structured application logging with API-key redaction."""

import logging
import re

_API_KEY_PATTERN = re.compile(r"af_[0-9a-f]{12}_[A-Za-z0-9_-]+")


class SecretRedactionFilter(logging.Filter):
    """Redact AeroFleet drone API keys from formatted log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if _API_KEY_PATTERN.search(message):
            record.msg = _API_KEY_PATTERN.sub("af_[REDACTED]", message)
            record.args = ()
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with consistent formatting and secret redaction."""
    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())

    redaction_filter = SecretRedactionFilter()

    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s %(levelname)s [%(name)s] %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S%z",
            )
        )
        handler.addFilter(redaction_filter)
        root_logger.addHandler(handler)
        return

    for handler in root_logger.handlers:
        if not any(isinstance(f, SecretRedactionFilter) for f in handler.filters):
            handler.addFilter(redaction_filter)
