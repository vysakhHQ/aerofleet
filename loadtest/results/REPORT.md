# AeroFleet Local Load-Test Results Report

- **Run ID:** `20261228080703-345f9d`
- **Timestamp (UTC):** `2026-12-28T08:10:06Z`
- **Baseline commit:** `250ed75bc6e32623e656689ce1dff6b4b7d38e86` (`main`)
- **Raw data:** [`results.json`](results.json)
- **Harness:** [`loadtest/loadtest.py`](../loadtest.py)

## Test Environment

| Component | Configuration |
| --- | --- |
| Host | Windows 11, 8 logical CPUs, `15.52 GB` RAM (`~3.05 GiB` free before run) |
| Target API | `http://127.0.0.1:8000` (`aerofleet-backend-1`, **dev Compose stack**, single worker, `uvicorn --reload`) |
| WebSocket | `ws://127.0.0.1:8000/api/v1/ws/telemetry` (1 authenticated operator socket, `Origin: http://127.0.0.1:5173`) |
| Database | `aerofleet-db-1` (`postgres:17-alpine`, loopback `127.0.0.1:5434`) |
| Backend settings | `app_env=development`, `db_pool_size=5`, `db_max_overflow=10` (max 15 DB connections), `offline_after_seconds=15.0`, `offline_check_interval_seconds=5.0`, `enable_offline_detector=True` |
| Pacing | Progressive tiers `5, 25, 100, 250, 500` drones at `1.0 Hz`, staggered across `[0, 1.0)` s; `5.0 s` warm-up + `20.0 s` measurement + `2.0 s` drain + `3.0 s` cool-down per tier |
| Payload | Valid bounded `AUTO_MISSION` telemetry, battery `75.5–95.0%` (above `25%` low-battery threshold to measure steady-state ingestion) |
| Client limits | `httpx.AsyncClient` (`max_connections = max(100, N+50)`), timeout `10.0 s` per phase (`connect` capped at `5.0 s`), `max_retries=1` |

> **Important:** These measurements test the **running local development Compose stack** (`uvicorn --reload` on a Windows bind mount, single worker, max 15 DB connections) — **not** a tuned production deployment or AWS EC2 host.

## Tier-by-Tier Results (`1.0 Hz`, `5 s` warm-up, `20 s` measured)

### Throughput, Errors & Persistence

| Tier (Drones) | Status | Actual Meas. (s) | Expected Events | Attempted | HTTP `201` | Successful req/s | HTTP Errors / Timeouts / Retries | Missed Ticks | Tier DB Rows (Warm-up + Meas.) | Window DB Rows* | DB Missing vs `201` |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| `5` | `completed` | `20.0` | `100` | `100` | `100` | `5.00` | `0 / 0 / 0` | `0` | `125 / 125` | `99` | `0` |
| `25` | `completed` | `20.0` | `500` | `500` | `500` | `25.00` | `0 / 0 / 0` | `0` | `625 / 625` | `499` | `0` |
| `100` | `completed` | `20.0` | `2,000` | `1,864` | `1,864` | `93.20` | `0 / 0 / 0` | `59` | `2,307 / 2,307` | `1,860` | `0` |
| `250` | `degraded` | `20.0` | `5,000` | `1,275` | `1,275` | `63.75` | `0 / 0 / 0` | `3,086` | `1,829 / 1,829` | `1,245` | `0` |
| `500` | `degraded` | `20.0` | `10,000` | `1,566` | `1,566` | `78.30` | `0 / 0 / 0` | `6,744` | `2,231 / 2,231` | `1,532` | `0` |

*\*`Window DB Rows` filters `recorded_at >= meas_start_wall`; the small `1–34` row gap vs HTTP `201` is boundary stragglers where early measurement ticks stamped `recorded_at` right as `mark_measure_start()` ran `pg_stat_database` over a thread. The exact per-tier owner-scoped row delta (`Tier DB Rows`) matched total HTTP `201` responses 100% on every tier (`7,117 / 7,117` total, `db_missing_vs_http_201 = 0`).*

### HTTP & WebSocket Latency (`ms`) and Delivery

| Tier | HTTP p50 | HTTP p95 | HTTP p99 | HTTP Max | WS Connected | WS Matched / Missing | WS Errors / Disconnects | WS Alerts | WS p50 | WS p95 | WS p99 | WS Max |
| ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `5` | `30.75` | `76.36` | `83.36` | `84.56` | `true` | `100 / 0` | `0 / 0` | `0` | `28.70` | `74.59` | `80.98` | `82.87` |
| `25` | `30.22` | `48.67` | `75.90` | `95.69` | `true` | `500 / 0` | `0 / 0` | `0` | `28.11` | `43.26` | `65.31` | `85.61` |
| `100` | `66.18` | `598.37` | `1,389.87` | `2,649.12` | `true` | `1,864 / 0` | `0 / 0` | `0` | `60.65` | `544.01` | `1,352.26` | `2,624.18` |
| `250` | `2,220.53` | `7,392.03` | `10,817.14` | `14,791.23` | `true` | `1,275 / 0` | `0 / 0` | `10` | `2,109.94` | `7,321.99` | `10,686.29` | `14,709.75` |
| `500` | `3,884.33` | `11,992.36` | `16,402.31` | `23,981.99` | `true` | `1,566 / 0` | `0 / 0` | `96` | `3,763.50` | `11,840.72` | `16,319.49` | `23,944.93` |

### PostgreSQL Throughput & Container Resources

| Tier | DB Window Inserts/s | `xact_commit` Δ | `xact_rollback` Δ | `tup_inserted` Δ | Backend CPU avg/max (%) | Backend Mem avg/max (MiB) | DB CPU avg/max (%) | DB Mem avg/max (MiB) | Frontend CPU avg (%) | Min Host Free RAM (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `5` | `4.95` | `117` | `109` | `130` | `12.62 / 20.00` | `101.1 / 101.4` | `4.93 / 10.36` | `64.9 / 65.1` | `1.42` | `2,290.9` |
| `25` | `24.95` | `502` | `500` | `492` | `48.64 / 66.46` | `102.5 / 109.2` | `8.39 / 14.52` | `65.0 / 65.3` | `1.77` | `2,765.1` |
| `100` | `93.00` | `1,983` | `1,872` | `1,917` | `91.66 / 137.18` | `109.2 / 109.5` | `23.08 / 34.89` | `78.0 / 94.1` | `1.15` | `2,642.0` |
| `250` | `62.25` | `1,541` | `1,426` | `1,478` | `58.47 / 102.14` | `118.4 / 119.0` | `15.82 / 40.57` | `77.1 / 97.5` | `0.00` | `2,639.6` |
| `500` | `76.60` | `2,107` | `1,810` | `1,992` | `79.05 / 99.98` | `119.7 / 121.1` | `29.85 / 55.57` | `84.2 / 98.6` | `0.00` | `2,568.0` |

## Key Findings & Bottlenecks

1. **Sustained clean capacity vs saturation ceiling (single dev worker):**
   - **Cleanly sustained:** `5` and `25` drones at `1 Hz` (`100%` delivery, `0` missed ticks, HTTP p50 `~30 ms`, p95 `49–76 ms`, WS p50 `~28 ms`).
   - **Peak observed throughput / saturation knee:** **`100` drones @ `1 Hz`** achieved **`93.20 req/s`** (`1,864 / 2,000`, `93.2%`), driving backend CPU to `91.66%` avg / `137.18%` peak while p95 latency jumped `12×` (`48.67 ms` → `598.37 ms`).
   - **Overloaded / queueing collapse:** `250` and `500` drones @ `1 Hz` **did not fail with HTTP errors**, but throughput regressed to `63.75–78.30 req/s` with `61.7%–67.4%` missed ticks and multi-second queueing (`p50 = 2.22–3.88 s`, `p99 = 10.82–16.40 s`).
2. **Data integrity remained 100% intact under overload:**
   - Across all `7,117` HTTP `201` telemetry writes (warm-up + measurement), **`7,117` rows persisted in PostgreSQL** (`0` lost rows) and **100% of measurement-window events were delivered over WebSocket** (`0` missing, `0` disconnects, `0` decode errors).
   - WS latency was consistently slightly *lower* than HTTP latency (`~2 ms` at low load) because `TelemetryService.ingest_telemetry()` publishes right after `commit()` before FastAPI serializes and flushes the HTTP `201` response.
3. **False-positive offline alerts during overload:**
   - Because request queueing pushed inter-commit gaps beyond `OFFLINE_AFTER_SECONDS=15.0`, the background offline detector legitimately emitted `10` `alert.updated` events at tier `250` and `96` events at tier `500` (`53` alert rows total before cleanup).
4. **Observed bottlenecks (no app code modified):**
   - **Single-process Python event loop + `uvicorn --reload`:** Backend CPU saturated around `~100%` (with baseline StatReload overhead over a Windows Docker bind mount).
   - **Small SQLAlchemy connection pool (`db_pool_size=5`, `db_max_overflow=10` = max 15 connections)** with `pool_pre_ping=True` (`backend/app/db/session.py:21`), adding an extra round-trip per request checkout.
   - **Memory stayed flat (`101 → 121 MiB` backend, `65 → 99 MiB` DB, `>= 2.29 GiB` host free RAM):** No memory leak detected.
5. **Metric interpretation note (`xact_rollback`):**
   - The `~1:1` `xact_rollback` count relative to `xact_commit` is **not** caused by failed database transactions. SQLAlchemy's default `reset_on_return="rollback"` issues a routine cleanup `ROLLBACK` when `get_db_session()` returns a pooled connection (`backend/app/db/session.py:67-73`). All `7,117 / 7,117` telemetry writes committed and persisted cleanly with `0` HTTP errors.

## Tested vs Untested Capacity

- **Tested and sustained cleanly (local dev stack):** Up to `25` concurrent drones at `1.0 Hz` (`0` missed ticks, `< 100 ms` p99).
- **Tested near ceiling (local dev stack):** `100` drones at `1.0 Hz` (`93.2%` of target rate, `p95 = 598 ms`, `p99 = 1.39 s`).
- **Tested and saturated/degraded (local dev stack):** `250` and `500` drones at `1.0 Hz` (severe queueing and missed ticks; `0` dropped accepted requests).
- **NOT tested:**
  - Production Docker Compose stack (`read_only: true`, no `--reload` watcher, tuned `DB_POOL_SIZE` / `DB_MAX_OVERFLOW`).
  - AWS EC2 `t3.small` performance, Caddy TLS overhead, or real WAN latency.
  - Multiple concurrent WebSocket dashboard subscribers (fan-out amplification).
  - Sustained multi-hour soak runs or battery-alert storms (`battery_pct < 25%`).
  - Multi-worker architecture (requires replacing the in-process `TelemetryBroadcaster` and offline detector).

## Cleanup Verification

- Isolated operator `owner_id=aae008c2-8481-4a0f-8e52-01b834408567` held `1` user, `500` drones, `7,117` telemetry rows, and `53` alerts prior to cleanup.
- All `500/500` drones deleted via `DELETE /api/v1/drones/{id}` (`0` errors, cascading telemetry and alerts), followed by exact deletion of the load-test operator row (`WHERE id = ... AND email = ...`).
- Post-cleanup owner rows: `{'users': 0, 'drones': 0, 'telemetry': 0, 'alerts': 0}`.
- Database counts restored exactly to pre-run baseline: `{'users': 1, 'drones': 1, 'telemetry': 43, 'alerts': 1}` (`baseline_restored_exactly: true`).

## Limitations

- Single client process (`loadtest.py`) running on the same Windows host as Docker Desktop shares CPU and loopback scheduling with the containers.
- `httpx` applies `read=10.0s` per socket phase, so `http_latency_max_ms` above `10 s` at tiers `250`–`500` reflects cumulative queueing across client event-loop scheduling, connection pool/write, and response phases (not hung timeouts).
- `pg_stat_database` deltas cover the entire database instance (only the single background offline detector shared the DB during the run).
- Do **not** extrapolate these local dev numbers to AWS EC2 `t3.small` or multi-tenant production capacity.
