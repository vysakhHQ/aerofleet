# AeroFleet

Production-oriented drone fleet telemetry platform.

## Current Status

**Milestone 5: Tests & Docker** (branch: `feat/milestone-5-docker`; built on Milestone 4 merge `fc5b037`).

Implemented in Milestone 1:
- FastAPI REST API (`/api/v1`) with standardized JSON error envelope and `X-Request-ID` correlation headers
- Environment-based configuration (`pydantic-settings`) with fail-fast production safety guards
- Asynchronous SQLAlchemy 2.x + `asyncpg` PostgreSQL layer
- Alembic migrations (`0001_initial_schema.py`) covering `users`, `drones`, `telemetry`, and `alerts`
- Drone API-key generation (CSPRNG) and HMAC-SHA256 hashing with server-side `API_KEY_PEPPER`
- Argon2id password hashing helper (`argon2-cffi`)
- Strictly authenticated telemetry ingestion (`X-Drone-API-Key`) with separate `recorded_at` and server-side `received_at` timestamps
- Flight telemetry fields prepared for future PX4 SITL / MAVLink integration
- Unit tests and real PostgreSQL integration tests (including Alembic upgrade/downgrade round-trip)

Implemented in Milestone 2:
- Standalone Python `asyncio` simulator (`simulator/`) running exactly five concurrent drone tasks
- Distinct bounded flight profiles (`orbit`, `figure_eight`, `corridor`, `hover_drift`, `perimeter`) with realistic altitude, heading, speed, battery drain/recharge, GPS, and RF metrics matching the Milestone 1 telemetry schema
- Shared `httpx.AsyncClient` with explicit timeouts, bounded exponential backoff + jitter on transient errors (`TimeoutException`, `TransportError`, `429`, `5xx`), and fail-fast handling on non-retryable client errors (`400`, `401`, `403`, `404`, `422`)
- Per-drone fault isolation, cooperative graceful shutdown (Windows + POSIX), redacted API-key logging, and transmission statistics
- Simulator unit/client/runner test suite using `httpx.MockTransport`

Implemented in Milestone 3:
- Configurable CORS origins (`CORS_ALLOWED_ORIGINS`, wildcard `*` rejected)
- In-process, owner-scoped `TelemetryBroadcaster` (`backend/app/core/realtime.py`) publishing strictly after successful DB commit (single-worker; no external broker)
- Authenticated WebSocket stream at `WS /api/v1/ws/telemetry` reusing operator role authorization and validating browser `Origin` headers
- Dark operational dashboard (`frontend/`): React + TypeScript + Vite + Tailwind CSS + React Leaflet/OpenStreetMap + Recharts
- REST snapshot + live WebSocket updates with deduplication, out-of-order protection, bounded chart history, staleness clock, bounded reconnect backoff, and alerts acknowledgement
- Backend WebSocket/CORS integration tests and frontend Vitest unit/component tests

Implemented in Milestone 4, Part 1:
- JWT access-token authentication stored strictly in `HttpOnly` cookies (`SameSite=Lax` by default; `Secure` enforced in `staging`/`production` and whenever `SameSite=None`)
- `POST /api/v1/auth/register` (assigns `operator` role; rejects role overrides), `POST /api/v1/auth/login`, `GET /api/v1/auth/me`, and `POST /api/v1/auth/logout`
- Strict `Origin`/`Referer` validation for state-changing browser requests plus HMAC-SHA256 CSRF token bound to the active session JWT (`X-CSRF-Token` header + readable CSRF cookie + JSON response for cross-site deployments)
- Shared REST and WebSocket JWT cookie authentication enforcing signature, `HS256` algorithm, `sub`/`iat`/`exp` claims, active account status, role restrictions (`operator`/`admin` for fleet routes), and owner isolation
- Development operator context removed as an API authentication fallback (invalid/expired JWTs never fall back)
- `X-Drone-API-Key` telemetry ingestion authentication preserved unchanged

Implemented in Milestone 4, Part 2:
- Alembic migration `0002_active_alert_unique_index` enforcing a partial unique index `uq_alerts_active_drone_type` on `(drone_id, alert_type) WHERE resolved_at IS NULL`
- In-transaction battery alert rules in `AlertService.evaluate_telemetry_alerts()` invoked by `TelemetryService.ingest_telemetry()`: warning below `25%`, escalation of the same active row to critical below `10%`, resolution on recovery `>=25%`, preserving acknowledgement audit metadata
- Lifespan-managed, cancellable `asyncio` offline detector (`backend/app/services/offline_detector.py`): sweeps every `5s` in a fresh `AsyncSession` using `FOR UPDATE SKIP LOCKED`, flags non-retired drones with `last_seen_at <= now - 15s`, skips never-seen and retired drones, and resolves offline alerts when telemetry resumes
- Post-commit `alert.updated` WebSocket events published strictly to the owning operator via `TelemetryBroadcaster` (covering battery transitions, offline detection, recovery, and acknowledgement)
- Frontend login/register screen, `/api/v1/auth/me` session bootstrap, `credentials: "include"`, in-memory CSRF token (`X-CSRF-Token`, never `localStorage`/`sessionStorage`), logout with WebSocket disposal, `401` session-expiration redirect without reconnect loops, live `alert.updated` reducer updates with deduplication, and active/resolved + severity display in `AlertsPanel`

Implemented in Milestone 5:
- Multi-stage non-root backend image (`backend/Dockerfile`, `python:3.13-slim`, `uid=10001`, `--workers 1` matching in-process broadcaster/offline detector)
- Multi-stage frontend image (`frontend/Dockerfile`, `node:24-alpine` dev target + `nginxinc/nginx-unprivileged:1.27-alpine` prod target serving built SPA and proxying `/api/` + `/api/v1/ws/`)
- Production-safe base `docker-compose.yml` (`db` Postgres 17 with named volume and NO public port, one-shot `migrate` running `alembic upgrade head` before `backend`, healthchecks on every service)
- `docker-compose.dev.yml` (loopback-only ports `5432`, `8000`, `5173`, hot reload, `AUTH_COOKIE_SECURE=false`) and `docker-compose.prod.yml` (`restart: always`, `read_only: true`, `tmpfs`, `no-new-privileges:true`, `AUTH_COOKIE_SECURE=true`, required `CORS_ALLOWED_ORIGINS`, zero DB/backend public ports)
- Root, backend, and frontend `.dockerignore` files plus separate `.env.example` (dev) and `.env.prod.example` (prod) templates

Not yet implemented (scheduled for future milestones): PX4/MAVLink ingestion (Milestone 6), CI/CD GitHub Actions (Milestone 7), and Terraform/AWS deployment (Milestone 8).

## Architecture Overview

```text
aerofleet/
├── .env.example
├── .gitignore
├── README.md
├── backend/
│   ├── pyproject.toml
│   ├── requirements.lock.txt
│   ├── alembic.ini
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/0001_initial_schema.py
│   ├── scripts/seed_dev.py
│   ├── app/
│   │   ├── main.py
│   │   ├── core/          # config, security, logging, exceptions, realtime
│   │   ├── db/            # SQLAlchemy Base and async session management
│   │   ├── models/        # User, Drone, Telemetry, Alert ORM models
│   │   ├── schemas/       # Pydantic v2 request/response schemas
│   │   ├── repositories/  # Async data-access layer
│   │   ├── services/      # Business logic & ownership enforcement
│   │   └── api/           # FastAPI dependencies, v1 REST & WebSocket routers
│   └── tests/
│       ├── unit/          # Config, security, schema validation
│       └── integration/   # Migrations, health, drones, telemetry, alerts, ws
├── simulator/
│   ├── .env.example
│   ├── pyproject.toml
│   ├── requirements.lock.txt
│   ├── aerofleet_sim/     # Five-drone asyncio flight model, HTTP client & runner
│   └── tests/
└── frontend/
    ├── .env.example
    ├── package.json
    ├── package-lock.json
    ├── vite.config.ts
    └── src/
        ├── config/        # Validated VITE_* environment config
        ├── types/         # Strict TypeScript mirrors of backend schemas
        ├── services/      # REST API client and resilient WebSocket client
        ├── state/         # Pure fleet reducer, selectors & hook
        ├── components/    # TopBar, DroneList, FleetMap, DetailPanel, Charts, Alerts
        └── test/          # Vitest unit & component tests
```

### Key Design Decisions
- **Identifiers:** UUID primary keys for `users`, `drones`, and `alerts`; `BIGINT GENERATED BY DEFAULT AS IDENTITY` for high-volume `telemetry`.
- **Timestamps:** All timestamps are timezone-aware `TIMESTAMPTZ` (UTC). `recorded_at` (device clock) and `received_at` (PostgreSQL `now()`) are stored separately.
- **Drone API Keys:** Format `af_<12-hex-prefix>_<urlsafe-32-bytes>`. Only `api_key_prefix` (for indexed lookup) and the HMAC-SHA256 digest (`API_KEY_PEPPER`) are stored. Plaintext keys are returned once on creation or rotation and redacted from logs.
- **User Passwords:** Hashed with Argon2id via `argon2-cffi`.
- **User Sessions & CSRF:** JWT access tokens (`sub`, `iat`, `exp`, `HS256`) are minted with `JWT_SECRET_KEY` (must be ≥32 chars and distinct from `API_KEY_PEPPER`) and stored exclusively in an `HttpOnly` cookie scoped to `/api/v1` (`SameSite=Lax` by default; `Secure` forced `true` in `staging`/`production` and when `SameSite=None`). JWTs are never returned in JSON bodies or accepted via URL query strings. State-changing endpoints validate `Origin`/`Referer` strictly against same-origin and `CORS_ALLOWED_ORIGINS`, and cookie-authenticated mutations also require an HMAC-SHA256 `X-CSRF-Token` derived from the active session JWT (returned in auth responses and mirrored in `aerofleet_csrf_token` for same-origin clients). Only active `operator` and `admin` roles may access fleet mutation/read routes (`403` for `viewer`, `401` for missing/invalid/expired tokens or inactive accounts). There is no development-operator fallback. Telemetry ingestion always requires a valid, unrevoked `X-Drone-API-Key`.

## Local Development Setup

### Prerequisites
- Python 3.13
- PostgreSQL 17 (either via Docker or a local installation)

### 1. Configure Environment Variables

Copy `.env.example` to `.env` and replace all `CHANGE_ME_*` placeholders:

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Never commit `.env` or real secrets.

### 2. Start PostgreSQL

**Option A — Docker (recommended when Docker Desktop is running):**

```powershell
docker run -d --name aerofleet-pg `
  -e POSTGRES_USER=aerofleet `
  -e POSTGRES_PASSWORD=YOUR_LOCAL_PASSWORD `
  -e POSTGRES_DB=aerofleet `
  -p 5432:5432 `
  postgres:17-alpine
docker exec aerofleet-pg createdb -U aerofleet aerofleet_test
```

**Option B — Local PostgreSQL Installation (if Docker is unavailable):**
1. Install PostgreSQL 17 using the official installer (`https://www.postgresql.org/download/`).
2. Create a local role and two databases: `aerofleet` and `aerofleet_test`.
3. Update `DATABASE_URL` and `TEST_DATABASE_URL` in `.env` with the local credentials.

### 3. Install Backend Dependencies

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt
pip install --no-deps -e .
```

### 4. Run Database Migrations

```powershell
alembic upgrade head
```

### 5. Seed Development Operator (Optional, Dev Only)

Ensure `APP_ENV=development`, `DEV_SEED_OPERATOR_EMAIL`, and `DEV_SEED_OPERATOR_PASSWORD` are set in `.env`:

```powershell
python scripts/seed_dev.py
```

The script refuses to run outside `development` or `test`.

### 6. Run the API Server

```powershell
uvicorn app.main:app --reload
```

Interactive OpenAPI documentation is available at `http://127.0.0.1:8000/docs`.

## API Endpoints (`/api/v1`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | None | Liveness probe |
| `GET` | `/health/ready` | None | Readiness probe (`SELECT 1`) |
| `POST` | `/auth/register` | Origin check | Register operator account (`role=operator`); sets `HttpOnly` JWT + CSRF cookies (`201`) |
| `POST` | `/auth/login` | Origin check | Authenticate active user via Argon2id; sets `HttpOnly` JWT + CSRF cookies |
| `GET` | `/auth/me` | JWT Cookie | Return authenticated user profile, `csrf_token`, and `expires_at` (all active roles) |
| `POST` | `/auth/logout` | Origin check (+ CSRF if session valid) | Clear session and CSRF cookies (`204 No Content`) |
| `POST` | `/drones` | Operator* + CSRF | Register drone; returns one-time `api_key` |
| `GET` | `/drones` | Operator* | List operator's drones (paginated) |
| `GET` | `/drones/{drone_id}` | Operator* | Get owned drone metadata |
| `PATCH` | `/drones/{drone_id}` | Operator* + CSRF | Update owned drone metadata or status |
| `DELETE` | `/drones/{drone_id}` | Operator* + CSRF | Delete owned drone (`204 No Content`; cascades telemetry and alerts) |
| `POST` | `/drones/{drone_id}/rotate-key` | Operator* + CSRF | Rotate API key; returns new one-time `api_key` |
| `POST` | `/drones/{drone_id}/revoke-key` | Operator* + CSRF | Revoke API key immediately |
| `POST` | `/drones/{drone_id}/telemetry` | `X-Drone-API-Key` | Ingest validated telemetry sample |
| `GET` | `/drones/{drone_id}/telemetry` | Operator* | Query telemetry history (time range, pagination) |
| `GET` | `/drones/{drone_id}/telemetry/latest` | Operator* | Get newest telemetry sample |
| `GET` | `/alerts` | Operator* | List alerts across operator's drones (optional `drone_id`, `severity`, `acknowledged`, pagination) |
| `PATCH` | `/alerts/{alert_id}/acknowledge` | Operator* + CSRF | Acknowledge owned alert idempotently (preserves initial `acknowledged_by` / `acknowledged_at`) |
| `GET` | `/drones/{drone_id}/alerts` | Operator* | List alerts for a specific owned drone (retained convenience route; optional `severity`, `acknowledged`, pagination) |
| `WS` | `/ws/telemetry` | Operator* (cookie) + `Origin` | Stream committed `telemetry.updated` events strictly for the authorized operator's drones (supports `{"type":"ping"}` → `{"type":"pong"}`) |

\* Operator routes require a valid `HttpOnly` JWT session cookie for an active `operator` or `admin` account (`403` for `viewer`, `401` for missing/invalid/expired tokens or inactive accounts). Unsafe HTTP methods (`POST`, `PATCH`, `DELETE`) also enforce strict `Origin`/`Referer` checks and the HMAC-bound `X-CSRF-Token` header. Cross-owner resource access returns `404` for single-resource routes (`drones/{drone_id}`, `alerts/{alert_id}/acknowledge`, and nested routes); filtering `GET /alerts` by another operator's `drone_id` returns an empty paginated result (`200 OK`, `total: 0`) without leaking existence.

**Repeated alert acknowledgement:** `PATCH /api/v1/alerts/{alert_id}/acknowledge` is idempotent (`200 OK`). If the alert is already acknowledged, the existing alert is returned unchanged so the original `acknowledged_by` and `acknowledged_at` (UTC) audit trail is preserved (protected by row-level `FOR UPDATE` locking).

## Quality Checks

```powershell
cd backend
ruff check .
ruff format --check .
pytest
```

Set `TEST_DATABASE_URL` in your environment (pointing to `aerofleet_test`) before running `pytest` so PostgreSQL integration and Alembic migration round-trip tests execute.

## Milestone 2: Five-Drone Simulator (`simulator/`)

The simulator is a standalone Python `asyncio` package under `simulator/` that posts validated telemetry for **exactly five** independently provisioned drones to `POST /api/v1/drones/{drone_id}/telemetry` using each drone's `X-Drone-API-Key` header.

### 1. Provision Five Drones (JWT Cookie Session)

With PostgreSQL running, migrations applied (`alembic upgrade head`), and the backend running with `APP_ENV=development` and a configured `JWT_SECRET_KEY`, sign in as an operator (created via `POST /api/v1/auth/register` or `python backend/scripts/seed_dev.py`) using a PowerShell `WebSession` (which stores the `HttpOnly` cookie in memory) and write the five drone IDs and one-time API keys **directly** to `simulator/.env` **without printing plaintext API keys to the terminal**:

```powershell
# Ensure simulator/.env does not already hold secrets you want to keep.
Copy-Item simulator\.env.example simulator\.env

$baseUrl = "http://127.0.0.1:8000/api/v1"
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$email = Read-Host "Operator email"
$password = Read-Host "Operator password" -AsSecureString
$plainPassword = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($password)
)
$loginBody = @{ email = $email; password = $plainPassword } | ConvertTo-Json
$auth = Invoke-RestMethod -Method Post -Uri "$baseUrl/auth/login" -ContentType "application/json" -Body $loginBody -WebSession $session
$plainPassword = $null
$headers = @{ "X-CSRF-Token" = $auth.csrf_token }

$envLines = Get-Content simulator\.env
for ($i = 1; $i -le 5; $i++) {
    $body = @{
        name          = "Atlas-0$i"
        serial_number = "AF-SIM-000$i"
        model         = "PX4-X500"
    } | ConvertTo-Json

    $created = Invoke-RestMethod -Method Post -Uri "$baseUrl/drones" -ContentType "application/json" -Headers $headers -Body $body -WebSession $session
    $envLines = $envLines -replace "^SIM_DRONE_${i}_ID=.*$", "SIM_DRONE_${i}_ID=$($created.id)"
    $envLines = $envLines -replace "^SIM_DRONE_${i}_API_KEY=.*$", "SIM_DRONE_${i}_API_KEY=$($created.api_key)"
    Write-Output "Provisioned Atlas-0$i (drone_id=$($created.id), prefix=$($created.api_key_prefix))"
}

Set-Content -Path simulator\.env -Value $envLines -Encoding utf8
```

> **Important:** Each drone's plaintext `api_key` is returned **once** at creation (or via `POST /api/v1/drones/{drone_id}/rotate-key`). Store it securely when first returned — the backend stores only the HMAC-SHA256 digest and can never return the plaintext again. Never commit `simulator/.env` or paste real keys into source files or chat logs.

### 2. Install Simulator Dependencies

```powershell
cd simulator
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt
pip install --no-deps -e .
```

### 3. Configure and Run

Review the non-secret settings in `simulator/.env` (e.g., `SIM_API_BASE_URL`, `SIM_INTERVAL_SECONDS`, `SIM_DURATION_SECONDS`, `SIM_MAX_RETRIES`, `SIM_HOME_LAT`, `SIM_HOME_LON`, `SIM_MAX_RADIUS_M`, optional `SIM_RANDOM_SEED`), then start the simulator:

```powershell
cd simulator
.\.venv\Scripts\python.exe -m aerofleet_sim
```

Set `SIM_DURATION_SECONDS=0` to run continuously; press `Ctrl+C` (or send `SIGTERM` on POSIX) for graceful shutdown and a final per-drone and fleet summary log.

### 4. Simulator Quality Checks

```powershell
cd simulator
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\pytest.exe -v
```

## Milestone 3: Live Dashboard (`frontend/`)

The live dashboard is a React + TypeScript + Vite application using Tailwind CSS, React Leaflet with OpenStreetMap tiles, and Recharts. It loads an initial REST snapshot, opens one owner-scoped WebSocket connection (`WS /api/v1/ws/telemetry`), deduplicates telemetry by database `id`, preserves chronological history up to `VITE_MAX_HISTORY_POINTS`, and recalculates connectivity status on a timer (`<=10s` Online / Active Flight when armed, `10-30s` Stale, `>30s` or no data Offline) independently of the persisted `drone.status` column.

### 1. Backend Environment for Local Dashboard

Ensure the backend `.env` (or process env) includes:

```dotenv
APP_ENV=development
JWT_SECRET_KEY=<generate-32-plus-random-chars-distinct-from-pepper>
CORS_ALLOWED_ORIGINS=http://127.0.0.1:5173,http://localhost:5173
```

Note: Frontend login/register, `credentials: "include"`, CSRF header handling, logout, and live `alert.updated` streaming are now wired in Milestone 4, Part 2. Never put drone API keys or backend secrets in `frontend/.env` (`VITE_*` variables are bundled into browser code).

### 2. Install and Run the Frontend

```powershell
cd frontend
npm ci
# Optional: Copy-Item .env.example .env to customize thresholds or API origin
npm run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` (both HTTP and WebSocket upgrades) to `VITE_DEV_PROXY_TARGET` (default `http://127.0.0.1:8000`).

### 3. Frontend Quality Checks & Build

```powershell
cd frontend
npm run lint
npx tsc -b --noEmit
npm test -- --run
npm run build
```

### 4. WebSocket Event Contract

`WS /api/v1/ws/telemetry` rejects disallowed browser `Origin` headers (`4403`), inactive/missing/disabled operator context (`4401`), and `viewer` role (`4403`) before accepting. Because browsers often mask pre-accept rejections as close code `1006`, the frontend confirms authorization via REST before opening the socket and re-checks REST auth after any failed handshake to avoid infinite reconnect loops.

```json
{
  "type": "telemetry.updated",
  "drone_id": "<uuid>",
  "last_seen_at": "2026-12-25T07:27:42.085008Z",
  "telemetry": {
    "id": 42,
    "drone_id": "<uuid>",
    "recorded_at": "...",
    "received_at": "...",
    "latitude": 12.9716,
    "longitude": 77.5946,
    "altitude_m": 65.5,
    "heading_deg": 90.0,
    "ground_speed_mps": 9.8,
    "vertical_speed_mps": 0.4,
    "battery_pct": 88.2,
    "battery_voltage_v": 24.6,
    "flight_mode": "AUTO_MISSION",
    "armed": true,
    "gps_satellites": 15,
    "gps_fix_type": "RTK_FIXED",
    "signal_strength_dbm": -55
  }
}
```

> **Single-worker scope:** `TelemetryBroadcaster` is in-process memory only. Multi-worker deployments require a shared pub/sub broker in a later milestone.

## Milestone 5: Docker Setup

### Prerequisites
- Docker Engine 24+ (or Docker Desktop) with Docker Compose v2/v5 (`docker compose`)

### Architecture
- **`db` (`postgres:17-alpine`)**: Persistent named volume `postgres_data`; healthcheck via `pg_isready`. **Not exposed on any host port** in `docker-compose.yml` / `docker-compose.prod.yml` (loopback-only `127.0.0.1:5432` in `docker-compose.dev.yml`).
- **`migrate` (`backend/Dockerfile`, `target: runtime`)**: One-shot container (`restart: "no"`) that waits for `db` healthy and runs `alembic upgrade head`. `backend` waits for `service_completed_successfully`.
- **`backend` (`backend/Dockerfile`, `target: runtime`)**: FastAPI + Uvicorn (`--workers 1`, non-root `uid=10001`), healthchecked at `/api/v1/health/ready`, `stop_grace_period: 15s`.
- **`frontend`**:
  - Dev (`target: dev`, `node:24-alpine`): Vite dev server on `127.0.0.1:5173` proxying `/api` (HTTP + WebSocket) to `http://backend:8000`.
  - Prod (`target: prod`, `nginxinc/nginx-unprivileged:1.27-alpine`): Serves built SPA on port `8080` (bound to `127.0.0.1:8080` by default behind an HTTPS reverse proxy), proxies `/api/` and `/api/v1/ws/` to `backend:8000` (preserving `Host:port` and `Origin`), exposes `/healthz`, and adds security headers.

### Environment Configuration
- **Development:** Copy `.env.example` to `.env` and replace all `CHANGE_ME_*` placeholders.
- **Production:** Copy `.env.prod.example` to `.env.prod` and replace every `CHANGE_ME_*` placeholder with strong, distinct secrets (`>=32` non-whitespace chars for `API_KEY_PEPPER` and `JWT_SECRET_KEY`). Use a **URL-safe** `POSTGRES_PASSWORD` (e.g., `python -c "import secrets; print(secrets.token_urlsafe(24))"`) because Compose interpolates it into `DATABASE_URL`.
- Never commit `.env`, `.env.prod`, keys, or certificates (all excluded by `.gitignore` and `.dockerignore`). Never put secrets in `VITE_*` variables.

### Development Stack
```powershell
Copy-Item .env.example .env
# Edit .env and replace all CHANGE_ME_* values first.
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build -d
```
- Frontend: `http://127.0.0.1:5173` (non-`Secure` `HttpOnly` cookies for local HTTP)
- Backend API/Docs: `http://127.0.0.1:8000/docs`
- PostgreSQL (host tools): `127.0.0.1:5432`

### Production Stack (behind HTTPS TLS proxy)
```powershell
Copy-Item .env.prod.example .env.prod
# Edit .env.prod with strong secrets and your real HTTPS CORS_ALLOWED_ORIGINS.
docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```
- Runs `backend` and `frontend` with `read_only: true`, `tmpfs`, `no-new-privileges:true`, `restart: always`, and `AUTH_COOKIE_SECURE=true`.
- Only `frontend` (`${FRONTEND_BIND:-127.0.0.1}:${FRONTEND_PORT:-8080}`) is published; terminate HTTPS in front of it.

### Migrations
- Automatic on startup via the one-shot `migrate` service (`alembic upgrade head`).
- Run or verify manually:
```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml run --rm migrate alembic current
docker compose -f docker-compose.yml -f docker-compose.dev.yml run --rm migrate alembic check
```

### Tests (against Compose DB or local tooling)
```powershell
# Backend tests (with dev stack db running on 127.0.0.1:5432 and aerofleet_test created)
cd backend
$env:TEST_DATABASE_URL = "postgresql+asyncpg://aerofleet:<YOUR_DEV_DB_PASSWORD>@127.0.0.1:5432/aerofleet_test"
.\.venv\Scripts\pytest.exe

# Frontend checks
cd frontend
npm run lint
npx tsc -b --noEmit
npm test -- --run
npm run build
```

### Logs & Stopping Containers
```powershell
# Follow logs for all services (or append e.g. backend / migrate / frontend)
docker compose -f docker-compose.yml -f docker-compose.dev.yml logs -f

# Stop and remove containers (preserves postgres_data volume)
docker compose -f docker-compose.yml -f docker-compose.dev.yml down
```

### Resetting the Development Database
> **Warning — Destructive:** Adding `-v` permanently deletes the `postgres_data` volume and **all** users, drones, telemetry, and alerts stored in the development database.

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml down -v
```
