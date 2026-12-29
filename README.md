# AeroFleet

**AeroFleet** is a full-stack drone fleet telemetry, live monitoring, and alerting platform built with FastAPI, PostgreSQL 17, React/TypeScript, Docker Compose, GitHub Actions, Terraform, and a live PX4 SITL + MAVLink bridge.

It provides per-drone authenticated telemetry ingestion, real-time owner-isolated WebSocket streaming, automated battery and connectivity alerting, a five-drone `asyncio` simulator, verified PX4 SITL integration, reproducible load-testing benchmarks, and validated (undeployed) AWS EC2 Terraform infrastructure.

---

## Project Overview

Small drone operators and robotics teams need a reliable ground-side backend that can ingest structured flight telemetry from heterogeneous vehicles (simulated fleets, PX4/MAVLink autopilots, or custom companions), store time-series history safely, isolate fleet data per operator, surface live position and health updates in a browser, and alert promptly when batteries drop or links go silent.

AeroFleet addresses this with a single, modular codebase covering the full path from autopilot protocol parsing through persistent storage, authenticated web UI, CI verification, load characterization, and cloud deployment automation.

---

## Key Capabilities

- **Authenticated telemetry ingestion:** Per-drone `X-Drone-API-Key` authentication with CSPRNG key generation (`af_<12-hex>_<token>`), HMAC-SHA256 storage using a server-side pepper, one-time key reveal, rotation, and instant revocation.
- **Time-series persistence & migrations:** Async SQLAlchemy 2.x + `asyncpg` on PostgreSQL 17 with Alembic migrations (`0001_initial_schema`, `0002_active_alert_unique_index`), UUID entity IDs, `BIGINT IDENTITY` telemetry rows, and separate device (`recorded_at`) vs server (`received_at`) UTC timestamps.
- **Multi-user session security:** Argon2id password hashing, `HttpOnly` JWT cookies (`HS256`, `SameSite=Lax`, `Secure` enforced in staging/production), strict `Origin`/`Referer` checks, HMAC-bound `X-CSRF-Token` validation, role enforcement (`operator`/`admin`), and strict owner isolation on every query and mutation.
- **Real-time WebSocket streaming:** Owner-scoped `WS /api/v1/ws/telemetry` broadcasting post-commit `telemetry.updated` and `alert.updated` events with periodic authorization revalidation, expiry enforcement (`4401`/`4403`), and ping/pong keep-alive.
- **Automated alerting:** Transactional low-battery warnings (`<25%`), critical escalation (`<10%`), and recovery resolution (`>=25%`) enforced by a partial unique index, plus a lifespan-managed `asyncio` offline detector (`FOR UPDATE SKIP LOCKED`, `15 s` timeout) and idempotent operator acknowledgement preserving audit history.
- **Live fleet dashboard:** React + TypeScript + Vite + Tailwind CSS UI featuring authentication views, fleet overview, interactive React Leaflet / OpenStreetMap map, Recharts time-series charts with bounded retention, staleness indicators, resilient WebSocket reconnection, and live alerts panel.
- **Five-drone Python simulator:** Standalone `asyncio` client (`simulator/`) flying five concurrent bounded missions (`orbit`, `figure_eight`, `corridor`, `hover_drift`, `perimeter`) with fault isolation, bounded exponential backoff, and secret-redacted logging.
- **PX4 SITL + MAVLink bridge:** Standalone `pymavlink` bridge (`px4/`) with independent receiver and publisher tasks, PX4 custom-mode decoding, GPS/battery freshness checks, wraparound/reboot handling, and verified live SITL ingestion.
- **Containerization, CI & IaC:** Multi-stage non-root Docker builds, dev/prod Compose overlays, a 7-job SHA-pinned GitHub Actions CI pipeline, reproducible local load-testing (`5–500` drones), and validated AWS EC2 Terraform code.

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Telemetry Sources"]
        PX4["PX4 SITL (gz_x500)<br/>+ MAVLink Bridge (px4/)"]
        SIM["Five-Drone Asyncio<br/>Simulator (simulator/)"]
    end

    subgraph Edge["Edge / Reverse Proxy"]
        NGINX["Nginx Unprivileged (prod :8080)<br/>or Vite Dev Server (:5173)"]
        CADDY["Caddy TLS Proxy (AWS IaC)<br/>:80/:443 Let's Encrypt"]
    end

    subgraph Backend["FastAPI Single-Worker Backend (:8000)"]
        API["REST API (/api/v1)<br/>Auth, Drones, Telemetry, Alerts"]
        WS["WebSocket (/api/v1/ws/telemetry)<br/>Cookie JWT + Origin + Revalidation"]
        SVC["Services<br/>AlertService + TelemetryService"]
        OFF["Offline Detector<br/>(asyncio task, 5s sweep)"]
        BC["TelemetryBroadcaster<br/>(in-process, owner-scoped)"]
    end

    DB[("PostgreSQL 17<br/>users, drones, telemetry, alerts")]
    UI["React + TypeScript Dashboard<br/>Leaflet Map + Recharts"]

    PX4 -->|"POST telemetry<br/>X-Drone-API-Key"| API
    SIM -->|"POST telemetry<br/>X-Drone-API-Key"| API
    UI <-->|"HTTPS / WSS (HttpOnly JWT + CSRF)"| CADDY
    CADDY -.->|"planned AWS EC2"| NGINX
    UI <-->|"HTTP / WS (local dev)"| NGINX
    NGINX -->|"/api/"| API
    NGINX -->|"/api/v1/ws/"| WS
    API --> SVC
    SVC -->|"asyncpg commit"| DB
    OFF -->|"FOR UPDATE SKIP LOCKED"| DB
    SVC -->|"post-commit"| BC
    OFF -->|"post-commit"| BC
    BC -->|"telemetry.updated / alert.updated"| WS
```

> **Note:** `Caddy` is defined in `infra/terraform/templates/user_data.sh.tftpl` for the undeployed AWS EC2 setup; locally, browsers talk directly to Vite (`:5173`) in dev or Nginx (`:8080`) in Docker prod preview. There is no Redis, Kafka, or multi-worker broker in this architecture.

---

## Technology Stack

| Component | Technologies |
| --- | --- |
| **Backend API** | Python 3.13, FastAPI, Pydantic v2, `pydantic-settings`, Uvicorn (`--workers 1`), `PyJWT`, `argon2-cffi`, `email-validator` |
| **Database & Migrations** | PostgreSQL 17 (`postgres:17-alpine`), SQLAlchemy 2.x (async), `asyncpg`, Alembic |
| **Frontend Dashboard** | React 19, TypeScript 6, Vite 8, Tailwind CSS 4, React Leaflet / OpenStreetMap, Recharts 3, Vitest 5, ESLint |
| **Simulator** | Python 3.13, `asyncio`, `httpx`, Pydantic v2 (`simulator/`, isolated `.venv`) |
| **PX4 / MAVLink** | Python 3.13, `pymavlink==2.4.50`, `httpx`, Pydantic v2 (`px4/`, isolated `.venv`), PX4 SITL + Gazebo Harmonic (`gz_x500`) |
| **Containers** | Docker (multi-stage non-root images), Docker Compose (`docker-compose.yml`, `.dev.yml`, `.prod.yml`), Nginx (`nginxinc/nginx-unprivileged:1.27-alpine`) |
| **CI/CD** | GitHub Actions (7 parallel jobs, SHA-pinned actions, BuildKit GHA cache, `postgres:17-alpine` service, Terraform `1.17.3`, ShellCheck) |
| **Infrastructure (IaC)** | Terraform (`>= 1.10, < 2.0`), `hashicorp/aws` `6.75.0` (locked), Caddy (Let's Encrypt HTTPS), AWS Budgets |
| **Testing & Quality** | `pytest`, `pytest-asyncio`, `httpx.MockTransport`, Vitest + Testing Library, Ruff, ESLint, `tsc -b --noEmit` |
| **Load Testing** | Custom Python `asyncio` harness (`loadtest/loadtest.py`) using `httpx`, `websockets`, and `docker stats` / `psql` sampling |

---

## Real PX4 SITL / MAVLink Integration

The bridge in [`px4/`](px4/) connects one PX4 SITL vehicle over MAVLink (`pymavlink==2.4.50`) and submits validated telemetry to `POST /api/v1/drones/{drone_id}/telemetry` via `X-Drone-API-Key`. It uses separate `asyncio` receiver and publisher tasks so HTTP latency or retry backoff never stalls MAVLink ingestion, decodes current PX4 `px4_custom_mode.h` modes (`POSCTL` sub-modes `0/1/2`, `AUTO` sub-modes), gates GPS/battery freshness independently without fabricating missing values, handles `uint32` `time_boot_ms` wraparound/reboots, and ignores GCS / non-autopilot heartbeats for link liveness.

### Verified End-to-End Evidence

Verified live on Windows 11 + WSL2 Ubuntu 24.04 LTS along the full path:

**PX4 SITL (`gz_x500`, headless, Gazebo Harmonic 8.16.0) → Windows MAVLink bridge (`px4/.venv`) → FastAPI → PostgreSQL 17 → authenticated WebSocket (`/api/v1/ws/telemetry`)**

- `43 / 43` telemetry submissions returned `HTTP 201 Created` (`0` HTTP/auth errors, `0` API-key leaks in logs).
- `43` rows persisted in PostgreSQL 17 with real Zurich SITL coordinates, MSL altitude, heading, speed, battery percentage/voltage, `AUTO_LOITER`, `armed=false`, `3D_FIX`, `gps_satellites=10`, `signal_strength_dbm=NULL`, and distinct `recorded_at` vs `received_at`.
- Authenticated WebSocket (`HTTP 101 Switching Protocols`) delivered live `telemetry.updated` events.
- Stopping PX4 triggered an automatic `offline` warning alert after `OFFLINE_AFTER_SECONDS=15`.

**Explicitly not tested (do not assume flight readiness):** armed flight, takeoff or mission execution, concurrent execution alongside the five-drone simulator, and visual browser sign-in/rendering during the PX4 run.

### Running PX4 SITL over Default WSL2 NAT (Verified)

PX4 SITL runs inside WSL2 **Ubuntu 24.04 LTS** (`HEADLESS=1 make px4_sitl gz_x500`). Under default WSL2 NAT networking, run the bridge on Windows (`PX4_MAVLINK_URL=udpin:0.0.0.0:14540`, `PX4_API_BASE_URL=http://127.0.0.1:8000`) without modifying `.wslconfig` or running `wsl --shutdown`:

1. Inside WSL2, discover the current Windows gateway IP dynamically (do not hardcode it):
   ```bash
   ip route show default | awk '{print $3; exit}'
   ```
2. At the PX4 shell (`pxh>`), redirect the onboard MAVLink stream to `<WIN_GATEWAY_IP>`:
   ```sh
   mavlink stop -u 14580
   mavlink start -x -u 14580 -r 4000000 -f -m onboard -o 14540 -t <WIN_GATEWAY_IP>
   ```
3. Provision one drone (`PX4-SITL-01`), write `PX4_DRONE_ID` and `PX4_DRONE_API_KEY` to `px4/.env`, and start the bridge in its isolated virtual environment:
   ```powershell
   cd px4
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.lock.txt
   pip install --no-deps -e .
   python -m mavlink_bridge
   ```

> Set `PX4_USE_RELATIVE_ALTITUDE=true` in `px4/.env` if you want AGL altitude comparable to the simulator; the default (`false`) uses MSL (`GLOBAL_POSITION_INT.alt`).

---

## Backend API, Auth, WebSockets & Alerts

### Authentication & Isolation Model
- **Drone ingestion (`X-Drone-API-Key`):** Format `af_<12-hex-prefix>_<urlsafe-32-bytes>`. Only `api_key_prefix` and HMAC-SHA256 digest (`API_KEY_PEPPER`) are stored. Plaintext keys are returned once at creation/rotation and redacted from logs.
- **Operator sessions:** Passwords hashed with Argon2id. JWTs (`sub`, `iat`, `exp`, `HS256`) live strictly in an `HttpOnly` cookie scoped to `/api/v1` (`SameSite=Lax` default; `Secure` forced in `staging`/`production` or when `SameSite=None`). Never returned in JSON bodies or URL query strings.
- **CSRF & roles:** State-changing browser requests enforce strict `Origin`/`Referer` validation plus an HMAC-SHA256 `X-CSRF-Token` bound to the active session JWT. Fleet routes require active `operator` or `admin` (`403` for `viewer`, `401` for missing/invalid/expired tokens). Cross-owner single-resource access returns `404`.
- **Single-worker design:** `TelemetryBroadcaster` and `offline_detector` run in-process (`uvicorn --workers 1`). Scaling horizontally would require an external pub/sub broker and leader election.

### Alert Lifecycle
- **Battery alerts (`AlertService.evaluate_telemetry_alerts()`):** Evaluated inside the telemetry ingestion transaction — creates `warning` below `25%`, escalates the same active row to `critical` below `10%`, and resolves when battery recovers `>=25%`. Migration `0002_active_alert_unique_index` enforces a partial unique index `uq_alerts_active_drone_type` on `(drone_id, alert_type) WHERE resolved_at IS NULL`.
- **Offline detector (`backend/app/services/offline_detector.py`):** Lifespan-managed cancellable `asyncio` task sweeping every `5 s` in a fresh `AsyncSession` with `FOR UPDATE SKIP LOCKED`. Flags non-retired drones with `last_seen_at <= now - 15 s`, skips never-seen/retired drones, and resolves offline alerts when telemetry resumes.
- **Acknowledgement:** `PATCH /api/v1/alerts/{alert_id}/acknowledge` is idempotent (`FOR UPDATE`), preserving the original `acknowledged_by` and `acknowledged_at` UTC audit trail.

### REST & WebSocket Endpoints (`/api/v1`)

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/health` | None | Liveness probe |
| `GET` | `/health/ready` | None | Readiness probe (`SELECT 1`) |
| `POST` | `/auth/register` | Origin check | Register operator account (`role=operator`); sets cookies (`201`) |
| `POST` | `/auth/login` | Origin check | Authenticate via Argon2id; sets `HttpOnly` JWT + CSRF cookies |
| `GET` | `/auth/me` | JWT Cookie | Current user profile, `csrf_token`, and `expires_at` |
| `POST` | `/auth/logout` | Origin check (+ CSRF if valid) | Clear session and CSRF cookies (`204`) |
| `POST` | `/drones` | Operator + CSRF | Register drone; returns one-time `api_key` |
| `GET` | `/drones` | Operator | List owned drones (paginated) |
| `GET` | `/drones/{drone_id}` | Operator | Get owned drone metadata |
| `PATCH` | `/drones/{drone_id}` | Operator + CSRF | Update owned drone metadata or status |
| `DELETE` | `/drones/{drone_id}` | Operator + CSRF | Delete owned drone (`204`; cascades telemetry & alerts) |
| `POST` | `/drones/{drone_id}/rotate-key` | Operator + CSRF | Rotate API key; returns new one-time `api_key` |
| `POST` | `/drones/{drone_id}/revoke-key` | Operator + CSRF | Revoke API key immediately |
| `POST` | `/drones/{drone_id}/telemetry` | `X-Drone-API-Key` | Ingest validated telemetry sample (`201`) |
| `GET` | `/drones/{drone_id}/telemetry` | Operator | Historical telemetry query (time range, pagination) |
| `GET` | `/drones/{drone_id}/telemetry/latest` | Operator | Latest telemetry sample |
| `GET` | `/alerts` | Operator | List alerts across owned drones (filters + pagination) |
| `PATCH` | `/alerts/{alert_id}/acknowledge` | Operator + CSRF | Idempotent alert acknowledgement |
| `GET` | `/drones/{drone_id}/alerts` | Operator | List alerts for one owned drone |
| `WS` | `/ws/telemetry` | JWT Cookie + Origin | Stream `telemetry.updated` & `alert.updated` (`ping`/`pong`) |

---

## Local Installation & Startup

### Prerequisites
- Docker Engine 24+ (or Docker Desktop) with Docker Compose v2+
- Python 3.13 and Node.js 24 (for running tests, simulator, or PX4 bridge locally)

### Quick Start — Docker Compose (Recommended)

```powershell
Copy-Item .env.example .env
# Generate distinct secrets (>= 32 chars) and a URL-safe POSTGRES_PASSWORD, then update .env:
python -c "import secrets; print(secrets.token_urlsafe(24))"
python -c "import secrets; print(secrets.token_urlsafe(32))"
python -c "import secrets; print(secrets.token_urlsafe(32))"

docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build -d
```

- Dashboard: `http://127.0.0.1:5173`
- API & OpenAPI docs: `http://127.0.0.1:8000/docs`
- PostgreSQL (loopback-only): `127.0.0.1:5432` (or set `POSTGRES_PORT` in `.env` if `5432` is busy)
- Automatic migrations run via the one-shot `migrate` service (`alembic upgrade head`) before `backend` starts.

Stop without deleting database data:

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml down
```

*(Adding `-v` permanently deletes the `postgres_data` volume.)*

### Production Compose Preview (Local)

```powershell
Copy-Item .env.prod.example .env.prod
# Replace every CHANGE_ME_* value and set CORS_ALLOWED_ORIGINS to your HTTPS origin.
docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Runs `backend` and `frontend` with `read_only: true`, `tmpfs`, `no-new-privileges:true`, `AUTH_COOKIE_SECURE=true`, and zero published database/backend ports. Only `frontend` (`${FRONTEND_BIND:-127.0.0.1}:${FRONTEND_PORT:-8080}`) is bound.

### Running the Five-Drone Simulator

With the backend running and an operator account registered, copy `simulator/.env.example` to `simulator/.env`, provision five drones via `POST /api/v1/drones` (writing `SIM_DRONE_{1..5}_ID` and `SIM_DRONE_{1..5}_API_KEY` directly into `simulator/.env` without printing keys), then run:

```powershell
cd simulator
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt
pip install --no-deps -e .
python -m aerofleet_sim
```

Set `SIM_DURATION_SECONDS=0` for continuous flight; press `Ctrl+C` for graceful shutdown and transmission statistics.

### Native Backend / Frontend Commands (Without Compose App Containers)

```powershell
# Backend (requires PostgreSQL 17 and DATABASE_URL set in .env)
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt
pip install --no-deps -e .
alembic upgrade head
uvicorn app.main:app --reload

# Frontend (separate terminal)
cd frontend
npm ci
npm run dev
```

---

## Environment Configuration

Copy the relevant template and replace all `CHANGE_ME_*` placeholders; never commit real `.env` files, keys, or secrets (all excluded by `.gitignore` and `.dockerignore`):

| Template | Purpose | Key Variables |
| --- | --- | --- |
| [`.env.example`](.env.example) | Local development & Compose dev | `APP_ENV`, `POSTGRES_*`, `DATABASE_URL`, `TEST_DATABASE_URL`, `API_KEY_PEPPER`, `JWT_SECRET_KEY`, `CORS_ALLOWED_ORIGINS` |
| [`.env.prod.example`](.env.prod.example) | Docker Compose production | Same core vars; requires HTTPS `CORS_ALLOWED_ORIGINS`, strong distinct secrets, URL-safe `POSTGRES_PASSWORD` |
| [`simulator/.env.example`](simulator/.env.example) | Five-drone simulator | `SIM_API_BASE_URL`, `SIM_DRONE_{1..5}_ID`, `SIM_DRONE_{1..5}_API_KEY`, `SIM_INTERVAL_SECONDS`, `SIM_DURATION_SECONDS` |
| [`px4/.env.example`](px4/.env.example) | PX4 MAVLink bridge | `PX4_API_BASE_URL`, `PX4_DRONE_ID`, `PX4_DRONE_API_KEY`, `PX4_MAVLINK_URL`, `PX4_USE_RELATIVE_ALTITUDE` |
| [`frontend/.env.example`](frontend/.env.example) | Optional UI tuning | `VITE_ONLINE_THRESHOLD_SECONDS`, `VITE_STALE_THRESHOLD_SECONDS`, `VITE_MAX_HISTORY_POINTS` (never put secrets in `VITE_*`) |
| [`infra/terraform/terraform.tfvars.example`](infra/terraform/terraform.tfvars.example) | AWS Terraform inputs | `aws_region`, `instance_type`, `admin_ssh_cidr`, `domain_name`, `acme_email`, `monthly_budget_limit_usd`, `budget_alert_emails` |

Safety guards in `backend/app/core/config.py` fail startup if `API_KEY_PEPPER` or `JWT_SECRET_KEY` is shorter than 32 non-whitespace characters, identical, or contains `CHANGE_ME` in `staging`/`production`, or if wildcard `*` appears in `CORS_ALLOWED_ORIGINS`.

---

## Testing & CI

Continuous integration in [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on `pull_request` (`main`), `push` (`main`), and `workflow_dispatch`, using read-only `GITHUB_TOKEN` permissions (`contents: read`), `persist-credentials: false`, concurrency cancellation for obsolete PR runs, SHA-pinned official actions, and zero repository secrets. CI validates code, containers, deployment scripts, and mocked Terraform configuration only; it **does not deploy to AWS** or require cloud credentials. *(Note: the updated 7-job workflow has been validated locally only and has not yet been pushed or run on GitHub Actions.)*

### Seven Parallel CI Jobs (`ubuntu-latest`)

| Job | Runtime / Services | Checks Executed |
| --- | --- | --- |
| **`backend`** | Python 3.13 + `postgres:17-alpine` | Locked install (`pip install -r requirements.lock.txt` + `--no-deps -e .`), `pip check`, `ruff check .`, `ruff format --check .`, `asyncpg` connectivity probe, `alembic upgrade head`, `alembic check`, `pytest -v -rs`, and JUnit XML gate failing on any skip/error or missing `tests.integration` testcase |
| **`simulator`** | Python 3.13 | Locked install, `pip check`, `ruff check .`, `ruff format --check .`, `pytest -v` |
| **`px4`** | Python 3.13 (full checkout for `backend/app/schemas/telemetry.py`) | Locked install, `pip check`, `ruff check .`, `ruff format --check .`, `pytest -v` |
| **`frontend`** | Node.js 24 | `npm ci`, `npm run lint`, `npm run typecheck`, `npm test -- --run`, `npm run build` |
| **`docker`** | Docker Buildx (GHA cache, `ignore-error=true`) | `docker compose config --quiet` (dev and prod with synthetic vars) + build-only validation of `backend` (`target: runtime`) and `frontend` (`target: prod`) with zero secret build args and no registry push |
| **`terraform`** | Terraform `1.17.3` (`hashicorp/setup-terraform`, `terraform_wrapper: false`) | `terraform fmt -check -recursive -diff`, `terraform init -backend=false -lockfile=readonly -input=false -no-color`, `terraform validate -no-color`, `terraform test -no-color` (mocked provider, no AWS calls) |
| **`deploy-script`** | Python 3.13 + Terraform `1.17.3` + ShellCheck | `bash -n infra/deploy/deploy.sh`; renders `user_data` in `$RUNNER_TEMP` (verifying gzip headroom `<= 14,336` B, embedded `deploy.sh` parity, and `bash -n` for `representative` and `non_repetitive_long`); guaranteed `shellcheck --severity=warning` on `infra/deploy/deploy.sh` and the rendered bootstrap; `python -m unittest discover -s infra/deploy/tests -v` |

The original five jobs (`backend`, `simulator`, `px4`, `frontend`, `docker`) were configured as required status checks on `main`; add `terraform` and `deploy-script` to branch protection once this updated workflow runs on GitHub.

### Local Verification Commands

```powershell
# Backend (set DATABASE_URL and TEST_DATABASE_URL using postgresql+asyncpg://)
cd backend
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe check
.\.venv\Scripts\pytest.exe -v -rs

# Simulator
cd simulator
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\pytest.exe -v

# PX4 bridge
cd px4
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\pytest.exe -v

# Frontend
cd frontend
npm ci
npm run lint
npm run typecheck
npm test -- --run
npm run build
```

---

## Load-Testing Results

Progressive local benchmarks were run with [`loadtest/loadtest.py`](loadtest/loadtest.py) against the **running local development Compose stack** (`uvicorn --reload` over a Windows bind mount, single worker, `db_pool_size=5`, `db_max_overflow=10`, PostgreSQL 17, 1 authenticated WebSocket subscriber). Each tier used `5 s` warm-up and `20 s` measured at `1.0 Hz`, staggered across `[0, 1.0) s`.

Raw data and full analysis: [`loadtest/results/REPORT.md`](loadtest/results/REPORT.md) and [`loadtest/results/results.json`](loadtest/results/results.json) (run `20261228080703-345f9d`).

| Drones (`1 Hz`) | Status | HTTP `201` / Expected | req/s | HTTP p50 / p95 / p99 (ms) | WS p50 / p95 / p99 (ms) | WS Miss | Tier DB Persisted / `201`* | Errors / Timeouts / Retries | Missed Ticks | Backend CPU avg/max (%) | DB CPU avg/max (%) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| `5` | `completed` | `100 / 100` | `5.00` | `30.75 / 76.36 / 83.36` | `28.70 / 74.59 / 80.98` | `0` | `125 / 125` | `0 / 0 / 0` | `0` | `12.62 / 20.00` | `4.93 / 10.36` |
| `25` | `completed` | `500 / 500` | `25.00` | `30.22 / 48.67 / 75.90` | `28.11 / 43.26 / 65.31` | `0` | `625 / 625` | `0 / 0 / 0` | `0` | `48.64 / 66.46` | `8.39 / 14.52` |
| `100` | `completed` | `1,864 / 2,000` | `93.20` | `66.18 / 598.37 / 1,389.87` | `60.65 / 544.01 / 1,352.26` | `0` | `2,307 / 2,307` | `0 / 0 / 0` | `59` | `91.66 / 137.18` | `23.08 / 34.89` |
| `250` | `degraded` | `1,275 / 5,000` | `63.75` | `2,220.53 / 7,392.03 / 10,817.14` | `2,109.94 / 7,321.99 / 10,686.29` | `0` | `1,829 / 1,829` | `0 / 0 / 0` | `3,086` | `58.47 / 102.14` | `15.82 / 40.57` |
| `500` | `degraded` | `1,566 / 10,000` | `78.30` | `3,884.33 / 11,992.36 / 16,402.31` | `3,763.50 / 11,840.72 / 16,319.49` | `0` | `2,231 / 2,231` | `0 / 0 / 0` | `6,744` | `79.05 / 99.98` | `29.85 / 55.57` |

*\*Includes warm-up + measurement rows; `7,117 / 7,117` HTTP `201` writes persisted with zero lost rows. All `500` test drones and the isolated test operator were deleted afterward, restoring the exact database baseline.*

---

## Honest Performance Limitations

- **Cleanly sustained (tested dev stack):** `5` and `25` drones at `1.0 Hz` (`100%` of expected updates, `0` missed ticks, HTTP p99 `< 85 ms`).
- **Near saturation ceiling:** `100` drones at `1.0 Hz` peaked at **`93.20 req/s`** (`1,864 / 2,000`) with backend CPU averaging `91.66%` and p95 climbing `12×` to `598.37 ms`.
- **Degraded / overloaded — NOT reliable at 250 or 500 drones:** AeroFleet **does not** reliably support `250` or `500` drones at `1 Hz` on this single development worker. Requests queued for multi-second latencies (`p50 = 2.22–3.88 s`, `p99 = 10.82–16.40 s`), `61.7%–67.4%` of scheduled ticks were missed, and commit delays triggered false-positive offline alerts (`OFFLINE_AFTER_SECONDS=15.0`). Zero accepted writes were lost (`0` HTTP errors, `0` dropped WebSocket messages), and memory stayed flat (`101–121 MiB` backend, `65–99 MiB` DB).
- **Observed bottlenecks:** Single-worker event loop with `uvicorn --reload` StatReload overhead on a Windows bind mount; max `15` pooled DB connections (`db_pool_size=5`, `db_max_overflow=10`) with `pool_pre_ping=True`; single load-generator process sharing CPU/loopback with Docker Desktop.
- **Note on `pg_stat_database.xact_rollback`:** Routine SQLAlchemy `reset_on_return="rollback"` pool cleanup increments `xact_rollback` alongside `xact_commit` and does **not** indicate failed database transactions.
- **Untested:** Tuned production Compose stack (no `--reload`), AWS EC2 `t3.small` throughput, Caddy TLS / WAN latency, multiple concurrent dashboard WebSocket clients, multi-hour soak tests, and low-battery alert storms.

---

## Terraform / AWS Deployment Architecture

> **Status: Infrastructure code is implemented and validated locally, but has NOT been deployed to AWS. Zero AWS resources have been created.**

[`infra/terraform/`](infra/terraform/) defines a cost-conscious single-host deployment (`terraform fmt`, `terraform init -backend=false -lockfile=readonly`, `terraform validate` with `hashicorp/terraform:1.17.3` and locked `hashicorp/aws` `6.75.0`, plus `bash -n` checks on bootstrap scripts):

- **Minimal networking:** Dedicated VPC (`10.20.0.0/16`), one public subnet, Internet Gateway, and route table — intentionally omitting NAT Gateways, ALBs, and RDS to keep baseline costs low (~USD 23/month estimate on `us-east-1` with `t3.small` + attached EIP + 50 GiB `gp3`, excl. egress/DNS).
- **Compute & storage:** Ubuntu 24.04 LTS (`x86_64`) EC2 instance (IMDSv2 enforced, encrypted `gp3` root volume) plus a separate encrypted `gp3` data volume (`prevent_destroy = true`) mounted at `/mnt/aerofleet-data` for Docker's `data-root` (including `postgres_data`) and Caddy TLS state.
- **Access & security:** Security group exposes `80`/`443` and optional SSH restricted to `var.admin_ssh_cidr` (rejects `0.0.0.0/0` and CIDRs broader than `/16`). PostgreSQL (`5432`), FastAPI (`8000`), and Nginx (`8080`) remain private. Least-privilege IAM role attaches only `AmazonSSMManagedInstanceCore`.
- **Automated HTTPS & bootstrap:** `templates/user_data.sh.tftpl` contains zero secrets, writes `/etc/docker/daemon.json` before installing `docker-ce`, configures Caddy for automatic Let's Encrypt HTTPS proxying to `127.0.0.1:8080`, and installs `/opt/aerofleet/deploy.sh`.
- **Budget alerts:** Monthly `aws_budgets_budget` notifying `var.budget_alert_emails` at `80%` actual, `100%` actual, and `100%` forecasted (advisory alerts only, **not** a hard spending cap).

See [`infra/terraform/README.md`](infra/terraform/README.md) for prerequisites, deployment steps, cost assumptions, and teardown notes.

---

## Repository Structure

```text
aerofleet/
├── .github/workflows/ci.yml        # 7-job parallel SHA-pinned CI workflow
├── .env.example                    # Local development env template
├── .env.prod.example               # Production Compose env template
├── docker-compose.yml              # Base stack (db, migrate, backend, frontend)
├── docker-compose.dev.yml          # Loopback dev overrides + hot reload
├── docker-compose.prod.yml         # Hardened prod overrides (read-only fs, Secure cookies)
├── backend/
│   ├── Dockerfile                  # Multi-stage non-root python:3.13-slim image
│   ├── pyproject.toml              # Project metadata, pytest & Ruff config
│   ├── requirements.lock.txt       # Reproducible pinned backend deps
│   ├── alembic/                    # Migrations (0001_initial_schema, 0002_active_alert_unique_index)
│   ├── scripts/seed_dev.py         # Dev-only operator seed helper
│   ├── app/
│   │   ├── api/v1/                 # auth, drones, telemetry, alerts, health, ws routers
│   │   ├── core/                   # config, security, logging, exceptions, realtime
│   │   ├── db/                     # SQLAlchemy Base & async session factory
│   │   ├── models/                 # User, Drone, Telemetry, Alert ORM models
│   │   ├── repositories/           # Async query layer
│   │   ├── schemas/                # Pydantic v2 request/response contracts
│   │   └── services/               # Business logic, AlertService, offline_detector
│   └── tests/                      # unit/ and real PostgreSQL integration/ suites
├── frontend/
│   ├── Dockerfile                  # Multi-stage node:24-alpine + nginx-unprivileged
│   ├── nginx.conf                  # SPA fallback, security headers, API/WS proxy
│   ├── package.json                # React 19, Vite 8, Tailwind 4, Leaflet, Recharts
│   └── src/
│       ├── components/             # AuthScreen, TopBar, FleetMap, DetailPanel, Charts, Alerts
│       ├── services/               # REST client (CSRF + cookies) & resilient WS client
│       ├── state/                  # Fleet reducer, selectors & live hook
│       └── test/                   # Vitest unit & component tests
├── simulator/
│   ├── aerofleet_sim/              # Five-drone asyncio flight model, HTTP client & runner
│   ├── pyproject.toml
│   ├── requirements.lock.txt
│   └── tests/
├── px4/
│   ├── config.py                   # CWD-independent bridge configuration
│   ├── mavlink_bridge.py           # Concurrent MAVLink RX / HTTP TX bridge
│   ├── pyproject.toml
│   ├── requirements.lock.txt
│   └── tests/                      # 27 deterministic unit & regression tests
├── infra/terraform/
│   ├── versions.tf                 # Terraform >= 1.10, hashicorp/aws ~> 6.75
│   ├── variables.tf                # Validated inputs
│   ├── main.tf                     # VPC, SG, IAM, EC2, EIP, EBS, Budgets
│   ├── outputs.tf                  # Connection & DNS outputs
│   ├── .terraform.lock.hcl         # Locked AWS provider 6.75.0 (linux/windows amd64)
│   ├── terraform.tfvars.example    # Placeholder inputs only
│   ├── templates/user_data.sh.tftpl
│   └── README.md
└── loadtest/
    ├── loadtest.py                 # Progressive async load-testing harness
    ├── README.md
    └── results/                    # REPORT.md and raw results.json
```

---

## Future Improvements

- **Production-profile load testing:** Benchmark the non-`--reload` production Compose stack (and an actual EC2 host) with tuned `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` and optional telemetry batching to measure production capacity rather than dev-stack capacity.
- **Horizontal scaling:** Replace the in-process `TelemetryBroadcaster` and per-process offline detector with a shared pub/sub broker and coordinated worker lease so multiple API workers can serve high fleet counts and many concurrent dashboard viewers.
- **Armed PX4 SITL & multi-vehicle validation:** Extend live SITL testing beyond disarmed ground telemetry to armed takeoff/mission execution, battery drain/alert transitions, and concurrent simulated + PX4 vehicles.
- **Remote Terraform state & backups:** Move Terraform state to an encrypted S3 backend with locking and add scheduled off-instance PostgreSQL backups (`pg_dump` to S3 or EBS snapshots).
- **Observability:** Export Prometheus metrics and OpenTelemetry traces for ingestion latency, DB pool saturation, WebSocket client counts, and offline-detector sweep duration.
- **Alert & auth hardening:** Add server-side token revocation/refresh tokens, per-endpoint rate limiting, and optional external notification channels (email/webhook) for critical alerts.
