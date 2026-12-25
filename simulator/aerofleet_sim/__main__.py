"""CLI entrypoint for `python -m aerofleet_sim`."""

import asyncio
import logging
import sys

from pydantic import ValidationError

from aerofleet_sim.config import SimulatorSettings
from aerofleet_sim.logging_utils import configure_logging
from aerofleet_sim.runner import FleetSimulator

logger = logging.getLogger(__name__)


def _format_validation_error(exc: ValidationError) -> str:
    lines = ["Invalid simulator configuration:"]
    for err in exc.errors(include_input=False):
        loc = ".".join(str(part) for part in err.get("loc", ())) or "settings"
        lines.append(f"  - {loc}: {err.get('msg', 'invalid value')}")
    return "\n".join(lines)


def main() -> int:
    """Load settings, configure redacted logging, and run the five-drone fleet."""
    try:
        settings = SimulatorSettings()
    except ValidationError as exc:
        print(_format_validation_error(exc), file=sys.stderr)
        return 2

    raw_keys = [d.api_key.get_secret_value() for d in settings.build_drone_configs()]
    configure_logging(level=settings.sim_log_level, extra_secrets=raw_keys)

    simulator = FleetSimulator(settings)
    try:
        asyncio.run(simulator.run())
    except KeyboardInterrupt:
        logger.info("Interrupted by user; simulator shut down cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
