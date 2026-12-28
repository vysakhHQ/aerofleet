#!/usr/bin/env python3
"""Reproducible local load-testing harness for AeroFleet.

Exercises the existing REST telemetry ingestion API, HttpOnly JWT cookie auth,
PostgreSQL 17 persistence, and authenticated WebSocket fan-out without modifying
application source code or leaving test records behind.

Usage (from repository root using backend/.venv):
    backend\\.venv\\Scripts\\python.exe loadtest\\loadtest.py

All credentials (operator password, JWT cookie, CSRF token, and drone API keys)
stay strictly in memory and are never logged or written to disk.
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import math
import secrets
import statistics
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import websockets
from websockets.exceptions import ConnectionClosed

DEFAULT_TIERS = (5, 25, 100, 250, 500)


# ---------------------------------------------------------------------------
# System / Docker resource helpers (read-only)
# ---------------------------------------------------------------------------


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_host_free_ram_mb() -> float | None:
    """Return available physical host RAM in MiB (Windows ctypes or /proc/meminfo)."""
    if sys.platform == "win32":
        stat = _MemoryStatusEx()
        stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return stat.ullAvailPhys / (1024 * 1024)
        return None
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                kb = int(line.split()[1])
                return kb / 1024.0
    return None


def _parse_size_mib(text: str) -> float:
    """Convert Docker stats memory token (e.g. '112.4MiB', '1.2GiB') to MiB."""
    token = text.strip().split("/")[0].strip()
    units = [
        ("GiB", 1024.0),
        ("MiB", 1.0),
        ("KiB", 1.0 / 1024.0),
        ("GB", 1000.0 * 1000.0 / (1024.0 * 1024.0)),
        ("MB", 1000.0 / 1024.0),
        ("kB", 1000.0 / (1024.0 * 1024.0)),
        ("B", 1.0 / (1024.0 * 1024.0)),
    ]
    for suffix, mult in units:
        if token.endswith(suffix):
            return float(token[: -len(suffix)].strip()) * mult
    return 0.0


def sample_docker_stats(containers: list[str]) -> dict[str, dict[str, float]]:
    """Run one non-streaming `docker stats` snapshot (CPU % and MiB)."""
    cmd = [
        "docker",
        "stats",
        "--no-stream",
        "--format",
        "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}",
        *containers,
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    if proc.returncode != 0:
        return {}
    out: dict[str, dict[str, float]] = {}
    for line in proc.stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) != 3:
            continue
        name, cpu_s, mem_s = parts
        try:
            cpu_pct = float(cpu_s.rstrip("%").strip())
            mem_mib = _parse_size_mib(mem_s)
        except ValueError:
            continue
        out[name] = {"cpu_pct": cpu_pct, "mem_mib": mem_mib}
    return out


def psql_query(db_container: str, sql: str) -> str:
    """Execute a SQL statement inside the DB container using container-local credentials."""
    cmd = [
        "docker",
        "exec",
        db_container,
        "sh",
        "-c",
        'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAF":" -c "$1"',
        "sh",
        sql,
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql query failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def get_db_counts(db_container: str) -> dict[str, int]:
    raw = psql_query(
        db_container,
        "SELECT 'users', count(*) FROM users "
        "UNION ALL SELECT 'drones', count(*) FROM drones "
        "UNION ALL SELECT 'telemetry', count(*) FROM telemetry "
        "UNION ALL SELECT 'alerts', count(*) FROM alerts;",
    )
    counts: dict[str, int] = {}
    for line in raw.splitlines():
        k, v = line.split(":", 1)
        counts[k] = int(v)
    return counts


def get_pg_stats(db_container: str) -> dict[str, int]:
    raw = psql_query(
        db_container,
        "SELECT xact_commit, xact_rollback, tup_inserted "
        "FROM pg_stat_database WHERE datname = current_database();",
    )
    commit, rollback, inserted = raw.split(":", 2)
    return {
        "xact_commit": int(commit),
        "xact_rollback": int(rollback),
        "tup_inserted": int(inserted),
    }


def count_owner_telemetry(
    db_container: str, owner_id: str, start_iso: str, end_iso: str
) -> int:
    # owner_id validated as UUID, timestamps generated as ISO-8601 UTC strings internally.
    uuid.UUID(owner_id)
    raw = psql_query(
        db_container,
        "SELECT count(*) FROM telemetry t "
        "JOIN drones d ON d.id = t.drone_id "
        f"WHERE d.owner_id = '{owner_id}' "
        f"AND t.recorded_at >= '{start_iso}'::timestamptz "
        f"AND t.recorded_at <= '{end_iso}'::timestamptz;",
    )
    return int(raw or "0")


def count_owner_records(db_container: str, owner_id: str) -> dict[str, int]:
    uuid.UUID(owner_id)
    raw = psql_query(
        db_container,
        "SELECT 'users', count(*) FROM users WHERE id = '" + owner_id + "' "
        "UNION ALL SELECT 'drones', count(*) FROM drones WHERE owner_id = '"
        + owner_id
        + "' "
        "UNION ALL SELECT 'telemetry', count(*) FROM telemetry t "
        "JOIN drones d ON d.id = t.drone_id WHERE d.owner_id = '" + owner_id + "' "
        "UNION ALL SELECT 'alerts', count(*) FROM alerts a "
        "JOIN drones d ON d.id = a.drone_id WHERE d.owner_id = '" + owner_id + "';",
    )
    return {
        line.split(":", 1)[0]: int(line.split(":", 1)[1]) for line in raw.splitlines()
    }


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (p / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class DroneCred:
    index: int
    drone_id: str
    api_key: str  # Kept strictly in memory; never logged or serialized.


@dataclass
class TierResult:
    drones: int
    rate_hz: float
    warmup_seconds: float
    measure_seconds_target: float
    measure_seconds_actual: float
    expected_events: int
    attempted_requests: int
    succeeded_http_201: int
    failed_http_status: dict[str, int]
    timeouts: int
    transport_errors: int
    retries: int
    scheduler_missed_ticks: int
    successful_events_per_sec: float
    http_latency_p50_ms: float | None
    http_latency_p95_ms: float | None
    http_latency_p99_ms: float | None
    http_latency_max_ms: float | None
    ws_connected: bool
    ws_received_events: int
    ws_matched_events: int
    ws_missing_events: int
    ws_decode_errors: int
    ws_disconnects: int
    ws_alerts_received: int
    ws_latency_p50_ms: float | None
    ws_latency_p95_ms: float | None
    ws_latency_p99_ms: float | None
    ws_latency_max_ms: float | None
    db_persisted_events: int
    db_missing_vs_http_201: int
    db_tier_total_http_201: int
    db_tier_total_persisted: int
    db_xact_commits_delta: int
    db_xact_rollbacks_delta: int
    db_tuples_inserted_delta: int
    db_inserts_per_sec: float
    host_min_free_ram_mb: float | None
    resource_summary: dict[str, dict[str, float]] = field(default_factory=dict)
    status: str = "completed"
    stop_reason: str | None = None


def _build_payload(
    drone_idx: int, tick_num: int, recorded_at: datetime
) -> dict[str, Any]:
    angle = (drone_idx * 0.7) + (tick_num * 0.12)
    radius_deg = 0.002 + (drone_idx % 20) * 0.0002
    lat = round(37.7749 + radius_deg * math.sin(angle), 6)
    lon = round(-122.4194 + radius_deg * math.cos(angle), 6)
    heading = round((math.degrees(angle) + 90.0) % 360.0, 2)
    if heading >= 360.0:
        heading = 0.0
    # Stay safely above ALERT_LOW_BATTERY_PCT (25%) to measure steady-state telemetry ingestion.
    battery_pct = round(95.0 - ((drone_idx + tick_num) % 40) * 0.5, 2)
    voltage = round(19.8 + (battery_pct / 100.0) * 5.4, 2)
    return {
        "recorded_at": recorded_at.isoformat(),
        "latitude": lat,
        "longitude": lon,
        "altitude_m": round(60.0 + (drone_idx % 30) + 2.0 * math.sin(angle), 2),
        "heading_deg": heading,
        "ground_speed_mps": round(8.5 + (drone_idx % 5) * 0.8, 2),
        "vertical_speed_mps": round(0.4 * math.cos(angle), 2),
        "battery_pct": battery_pct,
        "battery_voltage_v": voltage,
        "flight_mode": "AUTO_MISSION",
        "armed": True,
        "gps_satellites": 14,
        "gps_fix_type": "RTK_FIXED",
        "signal_strength_dbm": -62 - (drone_idx % 15),
    }


def _event_key(drone_id: str, recorded_at: datetime) -> tuple[str, int]:
    return (drone_id, round(recorded_at.timestamp() * 1_000_000))


# ---------------------------------------------------------------------------
# Tier execution
# ---------------------------------------------------------------------------


async def run_tier(
    *,
    base_url: str,
    ws_url: str,
    origin: str,
    jwt_cookie_name: str,
    jwt_token: str,
    drones: list[DroneCred],
    rate_hz: float,
    warmup_s: float,
    measure_s: float,
    http_timeout_s: float,
    max_retries: int,
    db_container: str,
    owner_id: str,
    containers: list[str],
    min_free_ram_mb: float,
) -> TierResult:
    n = len(drones)
    interval_s = 1.0 / rate_hz
    expected_events = round(n * rate_hz * measure_s)
    meas_start_wall: datetime | None = None
    owner_rows_before_tier = (
        await asyncio.to_thread(count_owner_records, db_container, owner_id)
    )["telemetry"]

    # Shared in-memory metrics (single asyncio loop — no lock contention).
    sent_mono: dict[tuple[str, int], float] = {}
    ws_latencies_ms: list[float] = []
    ws_received_total = 0
    ws_matched = 0
    ws_decode_errors = 0
    ws_disconnects = 0
    ws_alerts = 0
    ws_connected = False
    ws_stop = asyncio.Event()

    http_latencies_ms: list[float] = []
    status_counts: dict[str, int] = {}
    attempted = 0
    succeeded = 0
    warmup_succeeded = 0
    timeouts = 0
    transport_errors = 0
    retries = 0
    missed_ticks = 0

    abort_event = asyncio.Event()
    abort_reason: str | None = None

    # Resource samples collected every ~2.5s during measurement.
    docker_samples: list[dict[str, dict[str, float]]] = []
    host_free_ram_samples: list[float] = []

    async def ws_reader() -> None:
        nonlocal ws_connected, ws_received_total, ws_matched, ws_decode_errors
        nonlocal ws_disconnects, ws_alerts
        headers = {
            "Origin": origin,
            "Cookie": f"{jwt_cookie_name}={jwt_token}",
        }
        try:
            async with websockets.connect(
                ws_url,
                additional_headers=headers,
                open_timeout=10,
                ping_interval=20,
                ping_timeout=20,
                max_queue=max(2048, n * 10),
            ) as ws:
                ws_connected = True
                while not ws_stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                    except TimeoutError:
                        continue
                    recv_mono = time.monotonic()
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        ws_decode_errors += 1
                        continue
                    msg_type = msg.get("type")
                    if msg_type == "alert.updated":
                        ws_alerts += 1
                        continue
                    if msg_type != "telemetry.updated":
                        continue
                    ws_received_total += 1
                    tel = msg.get("telemetry") or {}
                    rec_raw = tel.get("recorded_at")
                    d_id = msg.get("drone_id") or tel.get("drone_id")
                    if not rec_raw or not d_id:
                        continue
                    try:
                        rec_dt = datetime.fromisoformat(rec_raw)
                    except ValueError:
                        ws_decode_errors += 1
                        continue
                    key = _event_key(d_id, rec_dt)
                    t_send = sent_mono.pop(key, None)
                    if t_send is not None:
                        ws_matched += 1
                        ws_latencies_ms.append((recv_mono - t_send) * 1000.0)
        except ConnectionClosed:
            if not ws_stop.is_set():
                ws_disconnects += 1
        except Exception:  # noqa: BLE001 - record failure cleanly without leaking cookie
            ws_disconnects += 1

    async def resource_sampler(stop_ev: asyncio.Event) -> None:
        nonlocal abort_reason
        while not stop_ev.is_set():
            free_mb = get_host_free_ram_mb()
            if free_mb is not None:
                host_free_ram_samples.append(free_mb)
                if free_mb < min_free_ram_mb:
                    abort_reason = f"Host free RAM dropped below {min_free_ram_mb:.0f} MiB ({free_mb:.0f} MiB)"
                    abort_event.set()
                    return
            snap = await asyncio.to_thread(sample_docker_stats, containers)
            if snap:
                docker_samples.append(snap)
            try:
                await asyncio.wait_for(stop_ev.wait(), timeout=2.5)
            except TimeoutError:
                continue

    ws_task = asyncio.create_task(ws_reader())
    # Wait briefly for WebSocket handshake to settle before warm-up starts.
    for _ in range(40):
        if ws_connected or ws_disconnects > 0:
            break
        await asyncio.sleep(0.1)

    limits = httpx.Limits(
        max_connections=max(100, n + 50),
        max_keepalive_connections=max(100, n + 50),
    )
    timeout = httpx.Timeout(
        connect=min(5.0, http_timeout_s),
        read=http_timeout_s,
        write=http_timeout_s,
        pool=http_timeout_s,
    )

    sampler_stop = asyncio.Event()
    sampler_task = asyncio.create_task(resource_sampler(sampler_stop))

    pg_before: dict[str, int] = {}
    meas_start_mono = 0.0
    meas_end_mono = 0.0

    async with httpx.AsyncClient(
        base_url=base_url, limits=limits, timeout=timeout
    ) as client:
        t0_mono = time.monotonic()
        warmup_end_mono = t0_mono + warmup_s
        meas_start_mono = warmup_end_mono
        meas_end_mono = meas_start_mono + measure_s
        meas_start_wall = datetime.now(UTC)

        async def send_one(drone: DroneCred, tick_num: int, in_measure: bool) -> None:
            nonlocal attempted, succeeded, warmup_succeeded, timeouts, transport_errors
            nonlocal retries, abort_reason
            rec_dt = datetime.now(UTC)
            payload = _build_payload(drone.index, tick_num, rec_dt)
            key = _event_key(drone.drone_id, rec_dt)
            headers = {"X-Drone-API-Key": drone.api_key}
            url = f"/api/v1/drones/{drone.drone_id}/telemetry"

            if in_measure:
                attempted += 1

            for attempt in range(max_retries + 1):
                if abort_event.is_set():
                    return
                t_send = time.monotonic()
                if in_measure and attempt == 0:
                    sent_mono[key] = t_send
                try:
                    resp = await client.post(url, json=payload, headers=headers)
                    elapsed_ms = (time.monotonic() - t_send) * 1000.0
                    if resp.status_code == 201:
                        if in_measure:
                            succeeded += 1
                            http_latencies_ms.append(elapsed_ms)
                        else:
                            warmup_succeeded += 1
                        return
                    if resp.status_code >= 500 and attempt < max_retries:
                        if in_measure:
                            retries += 1
                        await asyncio.sleep(0.1 * (attempt + 1))
                        continue
                    if in_measure:
                        code_str = str(resp.status_code)
                        status_counts[code_str] = status_counts.get(code_str, 0) + 1
                        sent_mono.pop(key, None)
                    break
                except httpx.TimeoutException:
                    if attempt < max_retries:
                        if in_measure:
                            retries += 1
                        await asyncio.sleep(0.1 * (attempt + 1))
                        continue
                    if in_measure:
                        timeouts += 1
                        sent_mono.pop(key, None)
                    break
                except httpx.TransportError:
                    if attempt < max_retries:
                        if in_measure:
                            retries += 1
                        await asyncio.sleep(0.1 * (attempt + 1))
                        continue
                    if in_measure:
                        transport_errors += 1
                        sent_mono.pop(key, None)
                    break

            if in_measure and attempted >= 100:
                failed = attempted - succeeded
                if (failed / attempted) > 0.50:
                    abort_reason = (
                        f"HTTP failure rate exceeded 50% ({failed}/{attempted})"
                    )
                    abort_event.set()

        async def drone_worker(drone: DroneCred, idx: int) -> None:
            nonlocal missed_ticks
            # Stagger across one tick interval to avoid artificial simultaneous spike.
            phase_offset = (idx / max(1, n)) * interval_s
            next_due = t0_mono + phase_offset
            tick_num = 0
            while not abort_event.is_set():
                now = time.monotonic()
                if now >= meas_end_mono:
                    return
                if next_due > now:
                    await asyncio.sleep(min(next_due - now, meas_end_mono - now))
                    now = time.monotonic()
                if abort_event.is_set() or now >= meas_end_mono:
                    return
                in_measure = now >= meas_start_mono
                await send_one(drone, tick_num, in_measure)
                tick_num += 1
                next_due += interval_s
                now_after = time.monotonic()
                if next_due < now_after:
                    skipped = int((now_after - next_due) // interval_s) + 1
                    if in_measure:
                        missed_ticks += skipped
                    next_due += skipped * interval_s

        # Snapshot pg_stat_database right after warm-up ends (before measurement starts).
        async def mark_measure_start() -> None:
            nonlocal meas_start_wall, pg_before
            delay = max(0.0, warmup_end_mono - time.monotonic())
            if delay > 0:
                await asyncio.sleep(delay)
            meas_start_wall = datetime.now(UTC)
            pg_before = await asyncio.to_thread(get_pg_stats, db_container)

        marker_task = asyncio.create_task(mark_measure_start())
        workers = [
            asyncio.create_task(drone_worker(d, i)) for i, d in enumerate(drones)
        ]
        await asyncio.gather(*workers, marker_task)

        actual_end_mono = time.monotonic()
        # Allow brief drain window for in-flight WebSocket messages and DB visibility.
        await asyncio.sleep(2.0)

    sampler_stop.set()
    ws_stop.set()
    await asyncio.gather(sampler_task, ws_task, return_exceptions=True)

    pg_after = await asyncio.to_thread(get_pg_stats, db_container)
    actual_measure_s = max(0.001, min(actual_end_mono, meas_end_mono) - meas_start_mono)
    if abort_event.is_set():
        actual_measure_s = max(0.001, actual_end_mono - meas_start_mono)

    # Exact tier persistence check (warm-up + measurement combined) avoids timestamp edge drift.
    owner_rows_after_tier = (
        await asyncio.to_thread(count_owner_records, db_container, owner_id)
    )["telemetry"]
    db_tier_total_persisted = owner_rows_after_tier - owner_rows_before_tier
    db_tier_total_http_201 = warmup_succeeded + succeeded
    db_persisted_total = await asyncio.to_thread(
        count_owner_telemetry,
        db_container,
        owner_id,
        meas_start_wall.isoformat(),
        datetime.now(UTC).isoformat(),
    )
    # Note: warm-up rows may briefly straddle the boundary if a warm-up POST committed after meas_start_wall.
    if not pg_before:
        pg_before = pg_after

    xact_commits = pg_after["xact_commit"] - pg_before["xact_commit"]
    xact_rollbacks = pg_after["xact_rollback"] - pg_before["xact_rollback"]
    tup_inserted = pg_after["tup_inserted"] - pg_before["tup_inserted"]

    # Summarize Docker resource usage per container.
    resource_summary: dict[str, dict[str, float]] = {}
    for c in containers:
        cpus = [s[c]["cpu_pct"] for s in docker_samples if c in s]
        mems = [s[c]["mem_mib"] for s in docker_samples if c in s]
        if cpus and mems:
            resource_summary[c] = {
                "cpu_avg_pct": round(statistics.mean(cpus), 2),
                "cpu_max_pct": round(max(cpus), 2),
                "mem_avg_mib": round(statistics.mean(mems), 2),
                "mem_max_mib": round(max(mems), 2),
            }

    ws_missing = max(0, succeeded - ws_matched) if ws_connected else succeeded
    failed_total = attempted - succeeded
    failure_rate = (failed_total / attempted) if attempted else 0.0
    throughput = succeeded / actual_measure_s

    status = "completed"
    if abort_reason is not None:
        status = "aborted"
    elif failure_rate > 0.01 or throughput < (n * rate_hz * 0.90):
        status = "degraded"

    return TierResult(
        drones=n,
        rate_hz=rate_hz,
        warmup_seconds=warmup_s,
        measure_seconds_target=measure_s,
        measure_seconds_actual=round(actual_measure_s, 3),
        expected_events=expected_events,
        attempted_requests=attempted,
        succeeded_http_201=succeeded,
        failed_http_status=status_counts,
        timeouts=timeouts,
        transport_errors=transport_errors,
        retries=retries,
        scheduler_missed_ticks=missed_ticks,
        successful_events_per_sec=round(throughput, 2),
        http_latency_p50_ms=round(percentile(http_latencies_ms, 50), 2)
        if http_latencies_ms
        else None,
        http_latency_p95_ms=round(percentile(http_latencies_ms, 95), 2)
        if http_latencies_ms
        else None,
        http_latency_p99_ms=round(percentile(http_latencies_ms, 99), 2)
        if http_latencies_ms
        else None,
        http_latency_max_ms=round(max(http_latencies_ms), 2)
        if http_latencies_ms
        else None,
        ws_connected=ws_connected,
        ws_received_events=ws_received_total,
        ws_matched_events=ws_matched,
        ws_missing_events=ws_missing,
        ws_decode_errors=ws_decode_errors,
        ws_disconnects=ws_disconnects,
        ws_alerts_received=ws_alerts,
        ws_latency_p50_ms=round(percentile(ws_latencies_ms, 50), 2)
        if ws_latencies_ms
        else None,
        ws_latency_p95_ms=round(percentile(ws_latencies_ms, 95), 2)
        if ws_latencies_ms
        else None,
        ws_latency_p99_ms=round(percentile(ws_latencies_ms, 99), 2)
        if ws_latencies_ms
        else None,
        ws_latency_max_ms=round(max(ws_latencies_ms), 2) if ws_latencies_ms else None,
        db_persisted_events=db_persisted_total,
        db_missing_vs_http_201=db_tier_total_http_201 - db_tier_total_persisted,
        db_tier_total_http_201=db_tier_total_http_201,
        db_tier_total_persisted=db_tier_total_persisted,
        db_xact_commits_delta=xact_commits,
        db_xact_rollbacks_delta=xact_rollbacks,
        db_tuples_inserted_delta=tup_inserted,
        db_inserts_per_sec=round(db_persisted_total / actual_measure_s, 2),
        host_min_free_ram_mb=round(min(host_free_ram_samples), 1)
        if host_free_ram_samples
        else None,
        resource_summary=resource_summary,
        status=status,
        stop_reason=abort_reason,
    )


# ---------------------------------------------------------------------------
# Main orchestration & cleanup
# ---------------------------------------------------------------------------


async def run_loadtest(args: argparse.Namespace) -> int:
    run_id = datetime.now(UTC).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(3)
    operator_email = f"loadtest-{run_id}@example.com"
    operator_password = secrets.token_urlsafe(24)  # Never logged or saved.
    containers = ["aerofleet-backend-1", "aerofleet-db-1", "aerofleet-frontend-1"]
    tiers = [int(x.strip()) for x in args.tiers.split(",") if x.strip()]
    max_drones = max(tiers)

    baseline_counts = get_db_counts(args.db_container)
    print(
        f"[loadtest] run_id={run_id} tiers={tiers} rate_hz={args.rate_hz} "
        f"warmup={args.warmup}s measure={args.measure}s"
    )
    print(f"[loadtest] baseline DB counts: {baseline_counts}")

    results: list[TierResult] = []
    owner_id: str | None = None
    drones: list[DroneCred] = []
    jwt_token = ""
    csrf_token = ""
    stopped_early_reason: str | None = None
    cleanup_summary: dict[str, Any] = {}

    headers = {"Origin": args.origin}
    async with httpx.AsyncClient(
        base_url=args.base_url,
        timeout=httpx.Timeout(connect=5.0, read=20.0, write=10.0, pool=10.0),
    ) as admin:
        try:
            # 1. Register isolated loadtest operator.
            reg = await admin.post(
                "/api/v1/auth/register",
                json={
                    "email": operator_email,
                    "full_name": f"Loadtest Operator {run_id}",
                    "password": operator_password,
                },
                headers=headers,
            )
            if reg.status_code != 201:
                raise RuntimeError(
                    f"Operator registration failed with HTTP {reg.status_code}"
                )
            reg_body = reg.json()
            owner_id = reg_body["user"]["id"]
            csrf_token = reg_body["csrf_token"]
            jwt_token = admin.cookies.get(args.jwt_cookie_name) or ""
            if not jwt_token:
                raise RuntimeError(
                    f"Auth cookie {args.jwt_cookie_name} missing after register"
                )
            admin.headers["X-CSRF-Token"] = csrf_token
            print(f"[loadtest] registered isolated operator owner_id={owner_id}")

            # 2. Run tiers progressively, provisioning additional drones only as needed.
            for tier_n in tiers:
                if len(drones) < tier_n:
                    needed = tier_n - len(drones)
                    print(
                        f"[loadtest] provisioning {needed} test drones (total -> {tier_n})..."
                    )
                    for i in range(len(drones) + 1, tier_n + 1):
                        resp = await admin.post(
                            "/api/v1/drones",
                            json={
                                "name": f"LOADTEST-{run_id}-{i:04d}",
                                "serial_number": f"LT-{run_id}-{i:04d}",
                                "model": "loadtest-quad",
                            },
                            headers=headers,
                        )
                        if resp.status_code != 201:
                            raise RuntimeError(
                                f"Drone provisioning failed at #{i} with HTTP {resp.status_code}"
                            )
                        body = resp.json()
                        drones.append(
                            DroneCred(
                                index=i, drone_id=body["id"], api_key=body["api_key"]
                            )
                        )

                # Verify backend readiness before each tier.
                ready = await admin.get("/api/v1/health/ready")
                if ready.status_code != 200:
                    stopped_early_reason = f"Backend readiness returned HTTP {ready.status_code} before tier {tier_n}"
                    print(f"[loadtest] STOP: {stopped_early_reason}")
                    break

                print(f"[loadtest] === Tier {tier_n} drones @ {args.rate_hz} Hz ===")
                res = await run_tier(
                    base_url=args.base_url,
                    ws_url=args.ws_url,
                    origin=args.origin,
                    jwt_cookie_name=args.jwt_cookie_name,
                    jwt_token=jwt_token,
                    drones=drones[:tier_n],
                    rate_hz=args.rate_hz,
                    warmup_s=args.warmup,
                    measure_s=args.measure,
                    http_timeout_s=args.http_timeout,
                    max_retries=args.max_retries,
                    db_container=args.db_container,
                    owner_id=owner_id,
                    containers=containers,
                    min_free_ram_mb=args.min_free_ram_mb,
                )
                results.append(res)
                print(
                    f"[loadtest] tier={tier_n} status={res.status} "
                    f"ok={res.succeeded_http_201}/{res.expected_events} "
                    f"tps={res.successful_events_per_sec}/s "
                    f"http_ms=(p50={res.http_latency_p50_ms}, p95={res.http_latency_p95_ms}, p99={res.http_latency_p99_ms}) "
                    f"ws_ms=(p50={res.ws_latency_p50_ms}, p95={res.ws_latency_p95_ms}, p99={res.ws_latency_p99_ms}) "
                    f"ws_miss={res.ws_missing_events} db_rows={res.db_tier_total_persisted}/{res.db_tier_total_http_201} "
                    f"db_miss={res.db_missing_vs_http_201} "
                    f"timeouts={res.timeouts} err_status={res.failed_http_status} "
                    f"retries={res.retries} missed_ticks={res.scheduler_missed_ticks} "
                    f"min_free_ram_mb={res.host_min_free_ram_mb}"
                )

                # Stop safely if aborted or failure rate > 25%.
                fail_rate = (
                    (res.attempted_requests - res.succeeded_http_201)
                    / res.attempted_requests
                    if res.attempted_requests
                    else 0.0
                )
                if res.status == "aborted":
                    stopped_early_reason = res.stop_reason
                    print(
                        f"[loadtest] STOP after tier {tier_n}: {stopped_early_reason}"
                    )
                    break
                if fail_rate > 0.25:
                    stopped_early_reason = f"Tier {tier_n} exceeded 25% HTTP failure threshold ({fail_rate:.1%})"
                    print(f"[loadtest] STOP: {stopped_early_reason}")
                    break

                # Cool-down between tiers.
                if tier_n != tiers[-1]:
                    await asyncio.sleep(3.0)
        finally:
            if not args.no_cleanup and owner_id is not None:
                print(
                    f"[loadtest] verifying & cleaning up records strictly for owner_id={owner_id}..."
                )
                pre_del = count_owner_records(args.db_container, owner_id)
                deleted_via_api = 0
                api_del_errors = 0
                for d in drones:
                    try:
                        del_resp = await admin.delete(
                            f"/api/v1/drones/{d.drone_id}", headers=headers
                        )
                        if del_resp.status_code == 204:
                            deleted_via_api += 1
                        else:
                            api_del_errors += 1
                    except httpx.HTTPError:
                        api_del_errors += 1
                # Delete only the exact loadtest operator account we registered.
                uuid.UUID(owner_id)
                psql_query(
                    args.db_container,
                    f"DELETE FROM users WHERE id = '{owner_id}' AND email = '{operator_email}';",
                )
                post_del = count_owner_records(args.db_container, owner_id)
                after_counts = get_db_counts(args.db_container)
                cleanup_summary = {
                    "owner_id": owner_id,
                    "pre_cleanup_owner_records": pre_del,
                    "drones_deleted_via_api": deleted_via_api,
                    "drone_delete_errors": api_del_errors,
                    "post_cleanup_owner_records": post_del,
                    "baseline_db_counts": baseline_counts,
                    "final_db_counts": after_counts,
                    "baseline_restored_exactly": baseline_counts == after_counts,
                }
                print(
                    f"[loadtest] cleanup complete: remaining_owner_rows={post_del} "
                    f"baseline_restored={baseline_counts == after_counts}"
                )

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "run_id": run_id,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "target_url": args.base_url,
        "ws_url": args.ws_url,
        "requested_tiers": tiers,
        "max_drones_provisioned": max_drones
        if not stopped_early_reason
        else len(drones),
        "rate_hz": args.rate_hz,
        "warmup_seconds": args.warmup,
        "measure_seconds": args.measure,
        "http_timeout_seconds": args.http_timeout,
        "max_retries": args.max_retries,
        "stopped_early_reason": stopped_early_reason,
        "tiers": [asdict(r) for r in results],
        "cleanup": cleanup_summary,
    }
    json_path = out_dir / "results.json"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[loadtest] wrote {json_path}")
    return 0


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="AeroFleet local progressive load-testing harness"
    )
    p.add_argument("--base-url", default="http://127.0.0.1:8000")
    p.add_argument("--ws-url", default="ws://127.0.0.1:8000/api/v1/ws/telemetry")
    p.add_argument("--origin", default="http://127.0.0.1:5173")
    p.add_argument("--jwt-cookie-name", default="aerofleet_access_token")
    p.add_argument("--db-container", default="aerofleet-db-1")
    p.add_argument("--tiers", default=",".join(str(t) for t in DEFAULT_TIERS))
    p.add_argument("--rate-hz", type=float, default=1.0)
    p.add_argument("--warmup", type=float, default=5.0)
    p.add_argument("--measure", type=float, default=20.0)
    p.add_argument("--http-timeout", type=float, default=10.0)
    p.add_argument("--max-retries", type=int, default=1)
    p.add_argument("--min-free-ram-mb", type=float, default=512.0)
    p.add_argument("--output-dir", default="loadtest/results")
    p.add_argument("--no-cleanup", action="store_true")
    return p.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_loadtest(parse_args())))
