"""Logging setup with unconditional drone API-key redaction."""

import logging
import re
from collections.abc import Sequence

_API_KEY_PATTERN = re.compile(r"af_[0-9a-f]{12}_[A-Za-z0-9_-]+")


class SecretRedactionFilter(logging.Filter):
    """Redact AeroFleet drone API keys (and any registered raw secrets) from log records."""

    def __init__(self, extra_secrets: Sequence[str] = ()) -> None:
        super().__init__()
        self._extra_secrets = tuple(sorted({s for s in extra_secrets if s}, key=len, reverse=True))

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _API_KEY_PATTERN.sub("af_[REDACTED]", message)
        for secret in self._extra_secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "[REDACTED]")
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def configure_logging(level: str = "INFO", extra_secrets: Sequence[str] = ()) -> None:
    """Configure root logger with consistent formatting and secret redaction."""
    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())

    redaction_filter = SecretRedactionFilter(extra_secrets=extra_secrets)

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
        # Remove stale redaction filters so newly registered secrets are always covered.
        handler.filters = [f for f in handler.filters if not isinstance(f, SecretRedactionFilter)]
        handler.addFilter(redaction_filter)
