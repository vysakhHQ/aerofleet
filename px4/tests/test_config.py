"""Unit tests for PX4 bridge environment configuration validation."""

import uuid

import pytest
from pydantic import ValidationError

from config import BridgeSettings

VALID_DRONE_ID = str(uuid.uuid4())
VALID_KEY = "af_0123456789ab_" + "A" * 43


def test_valid_bridge_settings_and_ingest_url() -> None:
    cfg = BridgeSettings(
        _env_file=None,
        px4_api_base_url="http://127.0.0.1:8000/",
        px4_api_v1_prefix="/api/v1/",
        px4_drone_id=VALID_DRONE_ID,
        px4_drone_api_key=VALID_KEY,
        px4_mavlink_url="udpin:0.0.0.0:14540",
    )
    assert cfg.ingest_url == f"http://127.0.0.1:8000/api/v1/drones/{VALID_DRONE_ID}/telemetry"
    assert cfg.px4_target_system == 1


def test_rejects_placeholder_empty_and_bad_urls() -> None:
    with pytest.raises(ValidationError, match="CHANGE_ME"):
        BridgeSettings(
            _env_file=None,
            px4_drone_id=VALID_DRONE_ID,
            px4_drone_api_key="CHANGE_ME_PX4_DRONE_API_KEY",
        )

    with pytest.raises(ValidationError, match="nil UUID"):
        BridgeSettings(
            _env_file=None,
            px4_drone_id="00000000-0000-0000-0000-000000000000",
            px4_drone_api_key=VALID_KEY,
        )

    with pytest.raises(ValidationError, match="http://"):
        BridgeSettings(
            _env_file=None,
            px4_api_base_url="ftp://127.0.0.1:8000",
            px4_drone_id=VALID_DRONE_ID,
            px4_drone_api_key=VALID_KEY,
        )

    with pytest.raises(ValidationError, match="pymavlink scheme"):
        BridgeSettings(
            _env_file=None,
            px4_drone_id=VALID_DRONE_ID,
            px4_drone_api_key=VALID_KEY,
            px4_mavlink_url="http://127.0.0.1:14540",
        )


def test_rejects_inverted_retry_and_reconnect_delays() -> None:
    with pytest.raises(ValidationError, match="RECONNECT_MAX_DELAY"):
        BridgeSettings(
            _env_file=None,
            px4_drone_id=VALID_DRONE_ID,
            px4_drone_api_key=VALID_KEY,
            px4_reconnect_base_delay_seconds=5.0,
            px4_reconnect_max_delay_seconds=1.0,
        )

    with pytest.raises(ValidationError, match="RETRY_MAX_DELAY"):
        BridgeSettings(
            _env_file=None,
            px4_drone_id=VALID_DRONE_ID,
            px4_drone_api_key=VALID_KEY,
            px4_retry_base_delay_seconds=5.0,
            px4_retry_max_delay_seconds=1.0,
        )


def test_env_file_loads_from_px4_directory_regardless_of_cwd(tmp_path) -> None:
    import shutil
    import subprocess
    import sys

    import config

    pkg_dir = tmp_path / "isolated_px4"
    other_cwd = tmp_path / "other_cwd"
    pkg_dir.mkdir()
    other_cwd.mkdir()
    shutil.copy2(config.__file__, pkg_dir / "config.py")
    (pkg_dir / ".env").write_text(
        f"PX4_DRONE_ID={VALID_DRONE_ID}\n"
        f"PX4_DRONE_API_KEY={VALID_KEY}\n"
        "PX4_API_BASE_URL=http://127.0.0.1:9001\n",
        encoding="utf-8",
    )
    script = (
        f"import sys; sys.path.insert(0, {str(pkg_dir)!r}); "
        "from config import BridgeSettings; "
        "s = BridgeSettings(); "
        "assert s.px4_api_base_url == 'http://127.0.0.1:9001'; "
        f"assert str(s.px4_drone_id) == {VALID_DRONE_ID!r}"
    )
    proc = subprocess.run(  # noqa: S603 - invokes sys.executable with fixed test script
        [sys.executable, "-c", script],
        cwd=other_cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
