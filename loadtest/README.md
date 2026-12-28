# AeroFleet Local Load-Testing Harness

Isolated, reproducible Python `asyncio` load-testing tool exercising AeroFleet's existing REST telemetry ingestion API, HttpOnly JWT cookie authentication, PostgreSQL 17 persistence, and owner-scoped WebSocket streaming — without modifying production application code.

Uses only packages already installed in `backend/.venv` (`httpx`, `websockets`, and Python standard library).

## Safety Guarantees

- Registers a fresh isolated operator (`loadtest-<run_id>@example.com`) and tags every drone `LOADTEST-<run_id>-NNNN`.
- Keeps operator passwords, JWT cookies, CSRF tokens, and drone API keys strictly in memory (never printed or written to disk).
- Monitors host free RAM via OS APIs and stops early if free RAM drops below `--min-free-ram-mb` (default `512 MiB`) or HTTP failure rate exceeds `50%` during a tier (or `25%` between tiers).
- Deletes **only** its own drones via `DELETE /api/v1/drones/{id}` (owner-verified cascade) and its own exact operator row in `finally` — preserving all pre-existing data.

## Reproduce the Run

Ensure the local AeroFleet stack is running and healthy (`http://127.0.0.1:8000/api/v1/health/ready`). From the repository root:

```powershell
backend\.venv\Scripts\python.exe -u loadtest\loadtest.py `
  --tiers 5,25,100,250,500 `
  --rate-hz 1.0 `
  --warmup 5 `
  --measure 20 `
  --http-timeout 10 `
  --max-retries 1 `
  --min-free-ram-mb 512 `
  --output-dir loadtest\results
```

Outputs:
- `loadtest/results/results.json` — structured metrics for every completed/degraded/aborted tier and cleanup verification.
- See [`results/REPORT.md`](results/REPORT.md) for the recorded results from run `20261228080703-345f9d`.

## CLI Options

- `--base-url` (default `http://127.0.0.1:8000`)
- `--ws-url` (default `ws://127.0.0.1:8000/api/v1/ws/telemetry`)
- `--origin` (default `http://127.0.0.1:5173` — must match `CORS_ALLOWED_ORIGINS`)
- `--db-container` (default `aerofleet-db-1`)
- `--tiers` (default `5,25,100,250,500`)
- `--rate-hz` (default `1.0`)
- `--warmup` (default `5.0`)
- `--measure` (default `20.0`)
- `--no-cleanup` (disabled by default; leave unset for normal runs)
