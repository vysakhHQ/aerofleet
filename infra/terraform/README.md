# AeroFleet AWS Deployment (Terraform — Milestone 8)

> **Deployment status:** Infrastructure code and `deploy.sh` are **validated locally only** and have **NOT been deployed to AWS**. Zero AWS resources have been created.

Minimal, cost-conscious AWS EC2 deployment reusing the existing AeroFleet production Docker Compose stack (`docker-compose.yml` + `docker-compose.prod.yml`) behind **Caddy** for automated Let's Encrypt HTTPS termination.

## Architecture

- **Networking:** Dedicated VPC (`10.20.0.0/16`), one public subnet (`10.20.1.0/24`) pinned to the required `var.availability_zone` (no `names[0]` fallback), Internet Gateway, and public route table. **No NAT Gateway, no ALB, and no RDS** to avoid high fixed monthly costs.
- **Compute:** Single Ubuntu 24.04 LTS (`x86_64`) EC2 instance (default `t3.small`, 2 vCPU / 2 GiB RAM, IMDSv2 enforced with `http_put_response_hop_limit = 1`, `ignore_changes = [ami]`, encrypted `30 GiB gp3` root volume) inside `aws_subnet.public` with a **stable Elastic IP** for DNS. A dynamic `credit_specification` block sets **`cpu_credits = "standard"`** for `t2.*`, `t3.*`, and `t3a.*` instance types (omitted for non-burstable families) to eliminate surplus `$0.05/vCPU-hr` burst billing at the trade-off of baseline throttling once credits deplete.
- **Persistent storage:** Separate encrypted `gp3` EBS data volume (default `20` GiB, `lifecycle { prevent_destroy = true }`) explicitly pinned to the same `var.availability_zone` and mounted by UUID at `/mnt/aerofleet-data` holding Docker's `data-root` (`/mnt/aerofleet-data/docker`, including the `postgres_data` named volume) and Caddy's TLS/ACME state (`/mnt/aerofleet-data/caddy`, bind-mounted at `/var/lib/caddy` — no symlink). Systemd drop-ins prevent Docker and Caddy from starting if the persistent mounts are missing.
- **Security group:**
  - `TCP 443` and `TCP 80` (`0.0.0.0/0`): HTTPS traffic and Let's Encrypt HTTP-01 / HTTP→HTTPS redirect.
  - `TCP 22` (**absent by default**; `enable_ssh = false`): only created when explicitly opted in with **both** a restricted IPv4 `admin_ssh_cidr` (`>= /16`, prefer `/32`; `0.0.0.0/0` forbidden) and a valid OpenSSH `ssh_public_key`.
  - **PostgreSQL (`5432`), FastAPI (`8000`), and Nginx (`8080`) are never exposed publicly.**
- **Administrative access (SSM-first):** Default access is keyless **AWS Systems Manager Session Manager** via the least-privilege EC2 instance role (`AmazonSSMManagedInstanceCore` only, outbound HTTPS `443` allowed through the IGW — no VPC endpoints, NAT Gateway, static AWS keys, or extra paid services required). Note: live SSM connectivity has **not** yet been verified on an AWS EC2 instance.
- **TLS, Reverse Proxy & HTTP Security:** Caddy runs on the EC2 host (`:80` / `:443`), manages Let's Encrypt certificate issuance and renewal automatically, and proxies HTTP and WebSocket traffic to `http://127.0.0.1:8080` (`aerofleet-frontend-1` Nginx, which proxies `/api/` and `/api/v1/ws/` to `backend:8000`).
  - **Request-body limits:** `1 MB` at Caddy (`request_body { max_size 1MB }`) and `1m` at Nginx (`client_max_body_size 1m;`).
  - **Security headers & inheritance:** Caddy defines a reusable `(sec_headers)` snippet setting `Strict-Transport-Security "max-age=31536000; includeSubDomains"`, `X-Content-Type-Options "nosniff"`, `X-Frame-Options "DENY"`, `Referrer-Policy "strict-origin-when-cross-origin"`, `Content-Security-Policy-Report-Only`, and `-Server`. Importing `sec_headers` in both the site block and `handle_errors` ensures normal responses and Caddy-generated errors (including synthetic `413`) carry exactly one copy of each header (verified live on `caddy:2-alpine` `v2.11.9` → Nginx `1.27`). In `frontend/nginx.conf`, child locations declaring `add_header` (`/`, `/assets/`) explicitly repeat all 4 headers so Nginx does not drop `server`-level headers (`/api/`, `/api/v1/ws/`, and `/healthz` declare no `add_header` and inherit all 4).
  - **CSP mode (Report-Only):** Both Caddy and Nginx currently emit **`Content-Security-Policy-Report-Only`** (not yet enforced): `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https://*.tile.openstreetmap.org; connect-src 'self' ws: wss:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'`. It remains Report-Only until authenticated HTTPS runtime rendering (Leaflet/OSM tiles, Recharts tooltips, inline styles, `wss://`) is verified end-to-end.
  - **Rate limiting:** **Not implemented** in Caddy, Nginx, or FastAPI.
- **User-data size guard:** `aws_instance.app` passes gzipped `user_data_base64` (EC2 limit **`16,384` bytes** after base64 decoding). `tests/user_data_size.tftest.hcl` and CI's `deploy-script` job enforce a stricter **`14,336`-byte safety ceiling** (`2 KiB` headroom); latest local measurements are **`13,764 B`** (`representative`) and **`14,001 B`** (`non_repetitive_long`, `335 B` margin under `14,336 B`).
- **Budget guard:** Monthly AWS Budgets cost alert (default `$25/month`) notifying `var.budget_alert_emails` at **80% actual**, **100% actual**, and **100% forecasted**.

## Prerequisites

- **Terraform** `>= 1.10, < 2.0` (`hashicorp/aws ~> 6.75`).
- **AWS CLI v2** configured with credentials/profile permitted to manage VPC, EC2, EBS, IAM instance profiles, and AWS Budgets.
- **AWS Session Manager Plugin** installed locally (`session-manager-plugin`), plus caller IAM permissions `ssm:StartSession` (and `ssm:DescribeInstanceInformation`) on your operator identity to connect with `aws ssm start-session` (default SSM-only access).
- A **domain name** whose DNS `A` record you control.
- An **OpenSSH public key** (only required if you explicitly set `enable_ssh = true`).

> **Note:** On this deployment model, Terraform state is local by default (`terraform.tfstate`, ignored by Git). For team use, configure an encrypted remote S3 backend with locking in `versions.tf` before running `terraform init`.

## Deployment Steps

### 1. Configure variables

```powershell
cd infra\terraform
Copy-Item terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars` (gitignored — never commit it) with:
- Keep `enable_ssh = false` (recommended SSM-only default). Only if you genuinely need SSH (for example, `scp` file uploads), set `enable_ssh = true` together with **both** a restricted IPv4 `admin_ssh_cidr` (prefer `/32`) and a valid OpenSSH public key in `ssh_public_key` (never a private key).
- Your bare FQDN in `domain_name` (no `https://`).
- Real email addresses in `acme_email` and `budget_alert_emails`.
- An exact full 40-character lowercase Git commit SHA in `app_git_ref` (branch names and tags are rejected so deployments stay immutable; verify the target commit with `git rev-parse HEAD` locally before setting it).
- Desired `aws_region`, `instance_type`, and `monthly_budget_limit_usd`.
- **Required `availability_zone`** (no default — avoids silent selection via `available.names[0]`). Choose an available AZ in your region/account that supports your `instance_type`:
  ```powershell
  aws ec2 describe-availability-zones --region <aws_region> --filters Name=state,Values=available --query "AvailabilityZones[].ZoneName" --output table
  aws ec2 describe-instance-type-offerings --region <aws_region> --location-type availability-zone --filters Name=instance-type,Values=<instance_type> --query "InstanceTypeOfferings[].Location" --output table
  ```
  Terraform rejects empty values, placeholders, wrong-region zones, and zones not currently listed in `data.aws_availability_zones.available.names`.

> **Security trade-off:** SSM Session Manager avoids exposing TCP `22` to the internet, eliminates long-lived SSH keys on the host, and authenticates/audits access through IAM. Enabling SSH widens network exposure and requires managing key rotation and IP CIDR updates if your home/office IP changes.

### 2. Validate and review plan

```powershell
terraform init
terraform fmt -check -recursive
terraform validate
terraform plan -out=aerofleet.tfplan
```

Inspect every resource in the plan before applying.

### 3. Provision AWS infrastructure

```powershell
terraform apply aerofleet.tfplan
terraform output
```

> **Cost note:** Creating resources in AWS incurs charges. Do not apply until you have reviewed the plan and cost assumptions below.

### 4. Configure DNS (recommended before running `deploy.sh`)

Create an **`A` record** pointing `domain_name` to the `elastic_ip` output (see `dns_record_instruction` output), and verify resolution:

```powershell
Resolve-DnsName <domain_name> -Type A
```

Wait for bootstrap completion on the instance (`/var/lib/aerofleet-bootstrap.status` should report `status=complete`; full log at `/var/log/aerofleet-bootstrap.log`). **Caddy stays stopped and disabled during initial bootstrap** so Let's Encrypt issuance is not attempted before DNS and AeroFleet are ready.

### 5. Create and upload `.env.prod` securely

Generate strong, **distinct** secrets locally (URL-safe password for PostgreSQL):

```powershell
python -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(24))"
python -c "import secrets; print('API_KEY_PEPPER=' + secrets.token_urlsafe(32))"
python -c "import secrets; print('JWT_SECRET_KEY=' + secrets.token_urlsafe(32))"
```

Copy `.env.prod.example` to a temporary local file **outside Git** (or `.env.prod`, which is gitignored), fill in the values and set:

```dotenv
CORS_ALLOWED_ORIGINS=https://<domain_name>
```

Connect via the default `ssm_command` output (`aws ssm start-session --target <instance_id> --region <region>`), or via `ssh_command` only if you explicitly enabled SSH. Create `/opt/aerofleet/.env.prod` securely (over SSM, write directly using a root shell `sudo install -m 600 /dev/null /opt/aerofleet/.env.prod` and populate it without echoing secrets; if SSH is explicitly enabled, upload over `scp` and remove the temp file):

```bash
sudo install -m 600 -o root -g root /tmp/.env.prod /opt/aerofleet/.env.prod
rm -f /tmp/.env.prod
```

No secrets are ever passed through Terraform variables or `user_data`.

### 6. Start AeroFleet and verify HTTPS

On the EC2 host (via SSH or `aws ssm start-session` from `ssm_command` output):

```bash
sudo /opt/aerofleet/deploy.sh
```

`deploy.sh` executes explicit, stage-tracked deployments and records state (without secrets) to `/opt/aerofleet/deploy.status`:

1. **`validation`:** Verifies `/opt/aerofleet/.env.prod` (`0600`/`0400`, LF, no placeholders, strict non-echoing checks for required keys, URL-safe `POSTGRES_PASSWORD`, distinct 32+ char secrets, HTTPS `CORS_ALLOWED_ORIGINS`, `APP_ENV=production`, `DEBUG=false`, `FRONTEND_BIND=127.0.0.1`, `FRONTEND_PORT=8080`, and optional memory-limit overrides), rejects dirty working trees, checks mountpoints and inode identity, confirms `/opt/aerofleet/app` is in **detached HEAD** mode at the exact 40-char SHA, verifies required manifests (`docker-compose.yml`, `docker-compose.prod.yml`, Dockerfiles, `backend/alembic.ini`, `backend/alembic/versions`), and checks `docker compose version --short` is SemVer **`>= 2.24.4`** (rejecting `2.24.4` prereleases such as `2.24.4-rc.1`; accepting `+build` metadata; required for `!override`). Every post-initialization failure records `status=failed` in `/opt/aerofleet/deploy.status`.
2. **`build`:** Builds `migrate`, `backend`, and `frontend` images **before stopping healthy running services** (`docker compose ... build migrate backend frontend`). A build failure leaves the running stack untouched.
3. **Database & `migration-check`:** Ensures `db` is healthy (`up -d --wait db`), reads current `alembic_version` from PostgreSQL, and inspects the target commit's revision graph inside the newly built `migrate` image (without connecting to PostgreSQL). In normal mode, if the target commit does not have **exactly one** Alembic head or if the DB contains any revision unknown to the target commit (for example, a newer release already migrated), **`deploy.sh` aborts before backup, stopping `backend`, or running `migrate`**.
4. **`backup` (when migrations are pending):** Checks free space (`>= max(64 MiB, 2 × database size)`), creates temporary dump and checksum files under `/mnt/aerofleet-data/backups` (`0700` dir, `0600` files, container env credentials only — never on CLI/logs), checks non-empty, validates `pg_restore --list`, computes, reads back, and verifies SHA-256 against the temporary dump (`sha256sum -c`), then atomically publishes both final artifacts via non-overwriting `ln` (cleaning up incomplete temp or newly published artifacts on any failure or `INT`/`TERM` while preserving pre-existing backups). `BACKUP_FILE` is recorded only after both final artifacts succeed. Any failure aborts before migration. *(This shares the EBS data volume and protects against migration mistakes — it is **not** off-instance disaster recovery; copy verified backups off-instance.)*
5. **`stop-app` (when migrations are pending):** Stops `frontend` and `backend` (including the background offline detector) before running DDL. Expect brief downtime during migration.
6. **`migration` (when migrations are pending):** Runs `docker compose ... run --rm --no-deps migrate` explicitly (`docker-compose.prod.yml` overrides `backend.depends_on` to remove the base implicit `migrate` dependency; `db` sets `stop_grace_period: 30s`). Failure aborts before starting the new `backend`.
7. **`startup`:** Starts `backend` and `frontend` with `up -d --no-build --no-deps --remove-orphans backend frontend` (never re-runs or implicitly triggers `migrate`).
8. **`health-checks`:** Waits up to 90s for `http://127.0.0.1:8080/healthz` and `/api/v1/health/ready`.
9. **`caddy-activation`:** Runs the non-blocking advisory DNS check (`IMDSv2` vs `getent ahostsv4`), validates `/etc/caddy/Caddyfile`, runs `systemctl enable caddy`, starts/reloads `caddy.service`, and verifies `systemctl is-active --quiet caddy`.
10. **`target-sha-update`:** Atomically updates `/opt/aerofleet/target_sha` **only after every preceding stage succeeds**.
11. **Post-completion backup retention (when `MIGRATIONS_RUN=1` and `BACKUP_FILE` is set):** Only after `target-sha-update`, `DEPLOY_FINISHED=1`, and `status=complete` are recorded, `prune_old_premig_backups()` retains the **5 newest valid prior** premigration pairs plus the current deployment's backup (up to 6 total). It matches strictly `aerofleet_premig_YYYYMMDDTHHMMSSZ_([0-9]+_)?<sha12>.dump` (regular non-symlink non-empty file) with a single-line matching `.sha256` sidecar verified via `sha256sum -c`, sorted descending by basename (embedded UTC timestamp). Manual backups, unrelated files, and incomplete/invalid/corrupted pairs are never deleted (and never counted toward the 5 kept valid pairs). No pruning runs when `migrations_run=0` or after any failed stage. Each stale `.dump` is deleted before its `.sha256`; any `rm` failure logs a `WARNING:` (keeping the sidecar for an undeleted dump) and preserves exit status `0`. *(Note: `deploy.sh` does not currently use a concurrency lock such as `flock`, so avoid overlapping manual runs.)*

On failure or `SIGINT`/`SIGTERM` interruption, `deploy.sh` cleans up incomplete temporary files **and** any newly published incomplete final backup artifacts created by the current attempt (while preserving pre-existing backups), records `stage`, `status` (`failed`/`interrupted`), `exit_code`, `migrations_run`, and verified `backup_file` in `/opt/aerofleet/deploy.status`, preserves `PREV_SHA` in `target_sha`, leaves Caddy untouched if it failed before `caddy-activation`, **never** runs `alembic downgrade`, **never** auto-restores the database, and **never** silently restarts the previous application against a possibly incompatible schema.

`deploy.sh` is maintained as a standalone version-controlled script at `infra/deploy/deploy.sh`, embedded by Terraform into EC2 `user_data` at provisioning time (no runtime download from GitHub, S3, or external URLs), and installed to `/opt/aerofleet/deploy.sh` (`root:root`, `0750`) outside `/opt/aerofleet/app` so checkouts and offline rollbacks cannot overwrite or delete it.

### Safe Rollback Rules (`alembic downgrade` is NEVER the default)

- **Code-only rollback (explicit dual confirmation required):** To roll back to a previous commit **without** running migrations (for example, when the database schema is unchanged or an additive/expand-only migration already ran and is verified compatible with the older commit), pass **both** explicit flags plus `--sha`:
  ```bash
  sudo /opt/aerofleet/deploy.sh --sha <PREV_40_CHAR_SHA> --rollback-code-only --confirm-schema-compatible
  ```
  `deploy.sh` rejects `--rollback-code-only` without `--confirm-schema-compatible` (and vice versa), rejects `--rollback-code-only` without `--sha`, rejects uninitialized databases, and passes `--no-deps` so even pre-Task-11 commits with an implicit `depends_on: migrate` cannot launch Alembic.
- **When code-only rollback is UNSAFE:** Do **not** use `--rollback-code-only` if the newer release dropped/renamed columns, tightened `NOT NULL`/`CHECK`/unique constraints incompatibly, altered data semantics, or if compatibility is uncertain. Restore the verified pre-migration backup (Section 4C below) instead.
- **Never run `alembic downgrade` as the default production rollback:** `0001_initial_schema` `downgrade()` permanently drops all four tables, and `0002_active_alert_unique_index` `downgrade()` drops the partial unique index required by M4+ alert insertion.
- **Interrupted deployment recovery:** Inspect `sudo cat /opt/aerofleet/deploy.status` and `sudo docker compose --env-file /opt/aerofleet/.env.prod -f /opt/aerofleet/app/docker-compose.yml -f /opt/aerofleet/app/docker-compose.prod.yml ps --all`. If `migrations_run=0`, rerunning `deploy.sh --sha <PREV_SHA>` (or fixing forward with `--sha <TARGET_SHA>`) is safe. If `migrations_run=1`, check `alembic_version` and the recorded `backup_file` before deciding whether to fix forward, perform a verified code-only rollback, or restore the backup.
- **Expand/contract migrations for future releases:** Ship breaking schema changes in separate releases: (1) *expand* (nullable columns, new tables, concurrent indexes compatible with both old and new code), (2) deploy & backfill, (3) *contract* only after the prior release is no longer a rollback target.

In `production` and `staging`, FastAPI disables `/docs`, `/redoc`, and `/openapi.json` (they remain enabled in `development` and `test`).

### Container Memory Limits (`t3.small`, 2 GiB RAM)

`docker-compose.prod.yml` sets explicit Compose `mem_limit` caps (no Swarm required):

| Service | Env Override | Default | Role |
| --- | --- | --- | --- |
| `db` | `DB_MEM_LIMIT` | `512m` | PostgreSQL 17 Alpine |
| `migrate` | `MIGRATE_MEM_LIMIT` | `256m` | One-shot Alembic migration (invoked explicitly by `deploy.sh` after pre-migration backup) |
| `backend` | `BACKEND_MEM_LIMIT` | `512m` | FastAPI + uvicorn (`--workers 1`) |
| `frontend` | `FRONTEND_MEM_LIMIT` | `128m` | Nginx unprivileged static assets + proxy |

Steady-state container caps total **`1152 MiB`** (`512 + 512 + 128`), leaving **`896 MiB`** for Ubuntu, Docker, Caddy, `amazon-ssm-agent`, and page cache. When scaling to a larger instance (for example, `t3.medium`), override `DB_MEM_LIMIT`, `MIGRATE_MEM_LIMIT`, `BACKEND_MEM_LIMIT`, or `FRONTEND_MEM_LIMIT` in `/opt/aerofleet/.env.prod` and re-run `sudo /opt/aerofleet/deploy.sh`.

For subsequent updates, pass an explicit full 40-character commit SHA (the moving-branch `--pull` flag was removed so updates never drift unexpectedly):

```bash
sudo /opt/aerofleet/deploy.sh --sha <40-char-lowercase-commit-sha>
```

Re-running `sudo /opt/aerofleet/deploy.sh` (or `--sha` with the same commit) is safe and idempotent. Note: the AWS bootstrap and `deploy.sh` workflow have **not** been executed on AWS yet.

Verify externally:

```powershell
curl.exe -fsS https://<domain_name>/healthz
curl.exe -fsS https://<domain_name>/api/v1/health/ready
```

Check Caddy TLS status on the instance if HTTPS fails:

```bash
sudo systemctl status caddy
sudo journalctl -u caddy -n 50 --no-pager
```

## Persistent Storage, Systemd Ordering & Recovery

### Volume Layout

| Path | Backing / Source | Owner & Mode | Purpose |
| --- | --- | --- | --- |
| `/mnt/aerofleet-data` | Encrypted `gp3` EBS volume mounted by `UUID=<uuid>` (`ext4`, `defaults,nofail,noatime,x-systemd.device-timeout=30s`) | `root:root` `0755` | Persistent application data mount |
| `/mnt/aerofleet-data/docker` | Subdirectory on EBS data volume (`data-root` in `/etc/docker/daemon.json`) | `root:root` `0710` | Docker Engine state and Compose named volumes (including `postgres_data`) |
| `/mnt/aerofleet-data/caddy` | Subdirectory on EBS data volume | `caddy:caddy` `0750` | Persistent Caddy TLS certificates and ACME account state |
| `/var/lib/caddy` | Bind mount from `/mnt/aerofleet-data/caddy` (`none bind,nofail,x-systemd.requires-mounts-for=/mnt/aerofleet-data`) | `caddy:caddy` `0750` | Standard systemd-compatible Caddy state path (replaces the legacy symlink) |

### Formatting & Migration Safeguards

- Bootstrap refuses to touch the root disk/partition and runs a cache-bypassing `blkid -p` probe plus `lsblk` layout check before formatting.
- `mkfs.ext4 -L aerofleet-data` runs **only** when `blkid -p` reports exit code `2` (genuinely unformatted), no filesystem or partition table signature exists, no child partitions exist, and the device is not mounted. Existing `ext4` volumes are preserved untouched; non-`ext4` filesystems, partition tables, or probe errors abort bootstrap safely.
- `/etc/fstab` entries are updated atomically (conflict-checked; never appends duplicate or conflicting targets/sources).
- Legacy `/var/lib/caddy` symlinks pointing to `/mnt/aerofleet-data/caddy` are replaced with the bind mount without deleting data. Existing non-empty `/var/lib/caddy` directories are copied with `cp -a --update=none` (never overwriting existing EBS files) and moved to `/var/lib/caddy.pre-bind.<UTC_TIMESTAMP>`.

### Systemd Ordering & Reboot Behavior

- `/etc/systemd/system/docker.service.d/10-aerofleet-storage.conf` configures:
  - `RequiresMountsFor=/mnt/aerofleet-data`
  - `AssertPathIsMountPoint=/mnt/aerofleet-data`
- `/etc/systemd/system/caddy.service.d/10-aerofleet-storage.conf` configures:
  - `RequiresMountsFor=/mnt/aerofleet-data /var/lib/caddy`
  - `AssertPathIsMountPoint=/mnt/aerofleet-data`
  - `AssertPathIsMountPoint=/var/lib/caddy`
- Both `/etc/fstab` entries include `nofail` so a missing EBS volume never drops the instance into `emergency.target` and **SSM Session Manager stays reachable** for diagnosis. Because of `RequiresMountsFor=`, `AssertPathIsMountPoint=`, and `x-systemd.requires-mounts-for=/mnt/aerofleet-data`, neither `var-lib-caddy.mount`, `docker.service`, nor `caddy.service` will start (or fall back to the root filesystem) if the EBS volume is unmounted. `deploy.sh` also verifies both mountpoints and inode identity before running Docker Compose.
- `systemctl daemon-reload` runs after writing `/etc/fstab` updates and unit drop-ins. `aws_instance.app` passes `local.rendered_user_data_base64` (`base64gzip(templatefile(...))`; native Ubuntu 24.04 `cloud-init` gzip decompression) and enforces EC2's **16,384-byte pre-base64 gzip limit** via a `lifecycle.precondition` on `local.user_data_gzip_bytes` (validated offline with `terraform test`). Note: live EC2 reboot, `cloud-init` gzip decompression, bind-mount, and systemd ordering behavior have **not** yet been verified on AWS.

### Mount Verification

On the EC2 host (via SSM Session Manager):

```bash
findmnt /mnt/aerofleet-data /var/lib/caddy
lsblk -f
stat -c '%n %U:%G %a %d:%i' /mnt/aerofleet-data /mnt/aerofleet-data/docker /mnt/aerofleet-data/caddy /var/lib/caddy
grep -E '/mnt/aerofleet-data|/var/lib/caddy' /etc/fstab
systemctl show -p RequiresMountsFor -p AssertPathIsMountPoint docker.service caddy.service
```

### Safe Recovery (if a mount fails after reboot)

> **Caution:** Never delete, reformat, or run `mkfs.ext4` on the data volume as a recovery shortcut.

1. Connect via SSM Session Manager (stays available because of `nofail`).
2. Confirm `docker.service` and `caddy.service` are stopped/failed rather than writing to the root filesystem:
   ```bash
   systemctl status docker caddy --no-pager
   journalctl -u 'mnt-aerofleet\x2ddata.mount' -u var-lib-caddy.mount -n 50 --no-pager
   ```
3. Verify the EBS volume attachment and UUID match `/etc/fstab` (`lsblk -f` and AWS EC2 Console/CLI volume status).
4. If a filesystem check is needed on an **unmounted** volume, start read-only: `sudo fsck.ext4 -n <device>`. Back up via EBS snapshot before attempting any repair.
5. Once healthy, mount in order and start services:
   ```bash
   sudo mount /mnt/aerofleet-data
   sudo mount /var/lib/caddy
   sudo systemctl start docker caddy
   ```

### Bootstrap Failure Diagnosis & Stage Recovery (via SSM)

Bootstrap records progress to `/var/lib/aerofleet-bootstrap.status` and logs all output to `/var/log/aerofleet-bootstrap.log`. All `apt-get` commands use `-o DPkg::Lock::Timeout=60 -o Acquire::Retries=3`.

> **Caution:** Do **not** blindly re-run the entire cloud-init script (`/var/lib/cloud/instance/scripts/part-001`) on a host that already has live state—re-running Step 6 would overwrite `target_sha` with the initial `app_git_ref`, and re-running Step 5 disables/stops Caddy until `deploy.sh` runs again. Recover only the failed stage and remaining incomplete stages.

Connect via SSM Session Manager (`ssm_command` output) and inspect:

```bash
sudo cat /var/lib/aerofleet-bootstrap.status
sudo tail -n 80 /var/log/aerofleet-bootstrap.log
sudo cloud-init status --long
```

| Failed Stage | Safe Check & Recovery (preserves EBS data, Caddy state, `.env.prod`, and app state) |
| --- | --- |
| `1-base-packages` | Wait for `apt-daily` / `unattended-upgrades` locks (`sudo fuser /var/lib/dpkg/lock-frontend`), confirm outbound HTTPS/DNS, re-run the `apt-get` install line from Step 1, then run Steps 2–7. |
| `2-swapfile` | Check `swapon --show` and `ls -lh /swapfile*`. Remove only an incomplete `/swapfile.tmp` (never touch `/mnt/aerofleet-data`), recreate/activate `/swapfile` with `fallocate`/`chmod 600`/`mkswap`/`swapon`, verify `/etc/fstab` has `/swapfile`, then run Steps 3–7. |
| `3-ebs-storage` | Verify EBS attachment in EC2 and via `lsblk -f`. **Never reformat or delete the data volume.** Once attached (see **Safe Recovery** above), re-run Step 3 (safe on existing `ext4` and UUID `/etc/fstab`), then run Steps 4–7. |
| `4-docker` | Confirm `mountpoint -q /mnt/aerofleet-data` and `/etc/systemd/system/docker.service.d/10-aerofleet-storage.conf`. Check dpkg/network, run `sudo systemctl daemon-reload`, complete Step 4 `apt-get install`, enable/restart `docker`, then run Steps 5–7. |
| `5-caddy` | Confirm `mountpoint -q /mnt/aerofleet-data` and `ls -la /var/lib/caddy`. Check Cloudsmith reachability/dpkg locks, complete Step 5 (never delete `/mnt/aerofleet-data/caddy` or `.pre-bind.*` backups; keep Caddy stopped/disabled until `deploy.sh`), then run Steps 6–7. |
| `6-git-checkout` | Confirm `app_repo_url` is reachable and `app_git_ref` exists on `origin`. Inspect `sudo -u ubuntu git -C /opt/aerofleet/app status`. Only if `/opt/aerofleet/target_sha` has not yet been updated to a newer release, complete Step 6, then run Step 7. |
| `7-deploy-script` | Copy `infra/deploy/deploy.sh` to `/opt/aerofleet/deploy.sh` (`chown root:root`, `chmod 0750`) without touching `.env.prod`, `/opt/aerofleet/app`, or `/mnt/aerofleet-data`. |

### Intentional AMI Upgrades

`aws_instance.app` sets `lifecycle { ignore_changes = [ami] }` so routine Canonical Ubuntu 24.04 AMI refreshes returned by `data.aws_ami.ubuntu_24_04` (`most_recent = true`) cannot silently force instance replacement. Only `ami` is ignored — changes to `subnet_id`, `key_name`, `instance_type`, `metadata_options`, `root_block_device`, `iam_instance_profile`, `vpc_security_group_ids`, and `tags` remain visible in `terraform plan`.

To upgrade to a newer Ubuntu 24.04 AMI deliberately (expect brief downtime):

1. Back up PostgreSQL off-instance (`pg_dump`) and take an EBS snapshot of `aws_ebs_volume.data` (`prevent_destroy = true` protects it from destruction during replacement).
2. Preview and explicitly replace only the EC2 host (Terraform uses the latest `data.aws_ami.ubuntu_24_04.id` when creating the replacement, even with `ignore_changes = [ami]`):
   ```powershell
   terraform plan -replace=aws_instance.app -out=ami-upgrade.tfplan
   terraform apply ami-upgrade.tfplan
   ```
   *(If you need a pinned, reviewable AMI diff before replacing, temporarily replace `data.aws_ami.ubuntu_24_04.id` with the target AMI ID and remove `ignore_changes = [ami]` for that upgrade.)*
3. Wait for bootstrap completion (`/var/log/aerofleet-bootstrap.log`), verify `/mnt/aerofleet-data` and `/var/lib/caddy` mounted with existing data intact (bootstrap skips `mkfs.ext4` on existing `ext4`), recreate `/opt/aerofleet/.env.prod` (`chmod 600`) via SSM Session Manager, run `sudo /opt/aerofleet/deploy.sh`, and verify HTTPS `/healthz` and `/api/v1/health/ready`.

## Backup, Restore & Disaster Recovery Runbook

> **Scope & reality check:** Backups, snapshots, and Terraform state protection are currently **manual**. No automated cron/DLM snapshots, WAL archiving (PITR), off-instance backup upload, or remote Terraform S3 backend are configured. None of the AWS CLI recovery commands below have been executed against a live AWS account.

### 1. Persistent Assets & Locations

| Asset | Location | Included in `pg_dump`? | Included in EBS Snapshot? |
| --- | --- | --- | --- |
| PostgreSQL 17 database (`aerofleet_postgres_data`) | `/mnt/aerofleet-data/docker/volumes/aerofleet_postgres_data/_data` (mounted at `/var/lib/postgresql/data` in service `db`) | Yes (logical schema + data) | Yes (entire `ext4` volume) |
| Docker Engine state & Compose volumes | `/mnt/aerofleet-data/docker` (`data-root` in `/etc/docker/daemon.json`) | No | Yes |
| Caddy TLS certificates & ACME state | `/mnt/aerofleet-data/caddy` (bind-mounted at `/var/lib/caddy`) | No | Yes |
| Production env & secrets | `/opt/aerofleet/.env.prod` (`0600`, `root:root`, on root disk) | **No** | **No** |
| Deployed commit SHA | `/opt/aerofleet/target_sha` (on root disk; app clone at `/opt/aerofleet/app`) | **No** | **No** |
| Terraform state | `infra/terraform/terraform.tfstate` (local workstation, gitignored) | **No** | **No** |

*(Keep an encrypted off-instance copy of `/opt/aerofleet/.env.prod` values in a password manager — changing `POSTGRES_PASSWORD` breaks authentication against an existing `aerofleet_postgres_data` volume, changing `API_KEY_PEPPER` invalidates provisioned drone API keys, and changing `JWT_SECRET_KEY` invalidates active sessions.)*

### 2. Logical Backups vs. EBS Snapshots

| Aspect | PostgreSQL Logical Backup (`pg_dump --format=custom`) | Encrypted EBS Data-Volume Snapshot |
| --- | --- | --- |
| Consistency | Transactionally consistent MVCC snapshot **online** (zero DB downtime) | **Crash-consistent** online (PostgreSQL replays WAL on mount because `pg_wal` shares `/mnt/aerofleet-data/docker`); **application-consistent** if `frontend`, `backend`, and `db` are briefly stopped |
| Granularity | Single database (`POSTGRES_DB`), portable across hosts/PG upgrades | Whole `20` GiB `ext4` volume (DB + Docker state + Caddy TLS state) |
| Corruption safety | Rebuilds clean tables/indexes on restore | Copies filesystem/DB corruption or accidental `DROP TABLE` verbatim |
| Limitations | Excludes Caddy state, Docker volumes, `.env.prod`, and cluster-wide roles/globals; no PITR without WAL archiving; slower on very large DBs; **must be copied off-instance** (files left in `/mnt/aerofleet-data/backups` are lost if the volume is lost) | Cannot restore a single table; tied to `postgres:17-alpine` major version; does not back up root-disk files (`.env.prod`, `target_sha`); incurs ongoing snapshot storage charges per changed GiB-month; region-bound unless copied |

Use **both**: logical `pg_dump` backups for clean, portable database recovery and EBS snapshots for fast whole-volume recovery (including Caddy TLS/ACME state).

### 3. Realistic Manual RPO & RTO

| Scenario | Realistic RPO (Manual) | Realistic RTO (Manual) |
| --- | --- | --- |
| Logical DB restore onto healthy EC2 host | Time since last off-instance `pg_dump` (e.g., `24h` if run daily; total loss if never run) | ~15–45 min (SSM login, stop writers, restore, verify, start stack) |
| Root-instance loss (`aws_ebs_volume.data` intact) | **~0** for committed DB transactions & Caddy state (volume preserved); `.env.prod` depends on operator secret vault | ~30–60 min (`terraform apply -replace`, bootstrap, `.env.prod`, `deploy.sh` build/start) |
| Data-volume loss (restore from EBS snapshot) | Time since last completed EBS snapshot | ~45–90 min (create volume in same AZ, attach & reconcile Terraform state, mount, `.env.prod`, `deploy.sh`) |
| Full local-state + host/volume loss | Time since last off-instance `pg_dump` / snapshot + Terraform state copy | Several hours (re-import/re-provision infra, restore data & secrets, verify DNS/HTTPS) |

### 4. PostgreSQL Custom-Format Backup (`pg_dump`), Verification & Fresh-DB Restore

All commands run via SSM Session Manager in a **root shell** (`sudo -i`) so `/mnt/aerofleet-data/backups` (`0700`) and backup files (`0600`) stay private and redirections never fail. Credentials stay inside the running `db` container (`"$POSTGRES_USER"`, `"$POSTGRES_DB"`) and are never printed or passed on the CLI.

#### A. Create a custom-format backup

```bash
set -euo pipefail
umask 077

BACKUP_DIR="/mnt/aerofleet-data/backups"
install -d -o root -g root -m 0700 "${BACKUP_DIR}"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="${BACKUP_DIR}/aerofleet_${TS}.dump"
TMP_FILE="${BACKUP_FILE}.tmp"

if ! docker compose \
  --env-file /opt/aerofleet/.env.prod \
  -f /opt/aerofleet/app/docker-compose.yml \
  -f /opt/aerofleet/app/docker-compose.prod.yml \
  exec -T db sh -eu -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-acl' \
  > "${TMP_FILE}"; then
  rm -f "${TMP_FILE}"
  echo "ERROR: pg_dump failed; temporary archive removed." >&2
  exit 1
fi

test -s "${TMP_FILE}"
chmod 0600 "${TMP_FILE}"
mv -f "${TMP_FILE}" "${BACKUP_FILE}"
(cd "${BACKUP_DIR}" && sha256sum "$(basename "${BACKUP_FILE}")" > "$(basename "${BACKUP_FILE}").sha256")
chmod 0600 "${BACKUP_FILE}.sha256"
ls -lh "${BACKUP_FILE}" "${BACKUP_FILE}.sha256"
```

> **Off-instance durability:** Files under `/mnt/aerofleet-data/backups` share the same EBS volume as PostgreSQL and consume part of its `20` GiB capacity. Copy each verified `.dump` and `.sha256` to encrypted off-instance storage (for example, an encrypted operator workstation or private encrypted object storage) and prune old local dumps after off-instance verification.

#### B. Verify backup integrity

```bash
set -euo pipefail
BACKUP_FILE="/mnt/aerofleet-data/backups/<BACKUP_FILENAME>.dump"
BACKUP_DIR="$(dirname "${BACKUP_FILE}")"
BACKUP_BASE="$(basename "${BACKUP_FILE}")"

# 1. Verify SHA-256 checksum (works anywhere because .sha256 stores the basename)
(cd "${BACKUP_DIR}" && sha256sum -c "${BACKUP_BASE}.sha256")

# 2. Verify archive TOC is readable and contains Alembic + application tables
TOC="$(docker compose \
  --env-file /opt/aerofleet/.env.prod \
  -f /opt/aerofleet/app/docker-compose.yml \
  -f /opt/aerofleet/app/docker-compose.prod.yml \
  exec -T db pg_restore --list < "${BACKUP_FILE}")"
for tbl in alembic_version users drones telemetry alerts; do
  printf '%s\n' "${TOC}" | grep -Eq "TABLE public ${tbl} "
done
echo "Archive TOC check passed for: ${BACKUP_BASE}"
```

Checksum and TOC checks only confirm archive readability, not full restorability. Periodically test restoring the archive into a **disposable** local `postgres:17-alpine` container (with no network exposure and `--rm`) to confirm `--exit-on-error --single-transaction` succeeds and row counts match expectations.

#### C. Restore into a fresh PostgreSQL database

Before restoring, confirm the commit in `/opt/aerofleet/target_sha` matches (or is newer than) the backup's `alembic_version` revision — never start an older application release against a newer database schema.

```bash
set -euo pipefail
BACKUP_FILE="/mnt/aerofleet-data/backups/<BACKUP_FILENAME>.dump"
COMPOSE=(
  docker compose
  --env-file /opt/aerofleet/.env.prod
  -f /opt/aerofleet/app/docker-compose.yml
  -f /opt/aerofleet/app/docker-compose.prod.yml
)

# 1. Verify checksum before touching the database
(cd "$(dirname "${BACKUP_FILE}")" && sha256sum -c "$(basename "${BACKUP_FILE}").sha256")

# 2. Stop writers so no client holds connections or mutates data during restore
"${COMPOSE[@]}" stop frontend backend

# 3. Start db ONLY and wait until healthy (for a brand-new empty aerofleet_postgres_data volume)
"${COMPOSE[@]}" up -d --wait db

# 4. Restore atomically into the fresh empty POSTGRES_DB
"${COMPOSE[@]}" exec -T db sh -eu -c \
  'exec pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-acl --exit-on-error --single-transaction' \
  < "${BACKUP_FILE}"

# 5. Verify Alembic revision and table row counts before starting backend
"${COMPOSE[@]}" exec -T db sh -eu -c '
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT version_num FROM alembic_version;"
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
    SELECT table_name,
           (xpath('\''/row/cnt/text()'\'',
             query_to_xml(format('\''SELECT count(*) AS cnt FROM %I.%I'\'', table_schema, table_name), false, true, '\'''\''))
           )[1]::text::int AS row_count
    FROM information_schema.tables
    WHERE table_schema = '\''public'\''
    ORDER BY table_name;"
'

# 6. Start the stack (runs migrate safely; upgrades forward only if restoring an older revision)
/opt/aerofleet/deploy.sh
```

If restoring onto an **existing non-empty** `aerofleet_postgres_data` volume instead of a fresh empty volume, take a safety `pg_dump` first, then recreate a fresh empty volume (keeping a backup copy of Caddy TLS state untouched — it lives outside Docker in `/mnt/aerofleet-data/caddy`) or drop/recreate the empty database before running step 4. Never run `pg_restore` against a database with active `backend` traffic.

### 5. EBS Snapshot Creation & Restoration

Run these commands from your operator workstation with AWS CLI v2 (replace `<REGION>`, `<DATA_VOLUME_ID>`, `<SNAPSHOT_ID>`, and `<INSTANCE_AZ>` from `terraform output` / `aws ec2 describe-volumes`).

#### A. Create a snapshot

For an **application-consistent** snapshot (brief downtime), stop `frontend`, `backend`, and `db` on the host first (`sudo docker compose --env-file /opt/aerofleet/.env.prod -f /opt/aerofleet/app/docker-compose.yml -f /opt/aerofleet/app/docker-compose.prod.yml stop frontend backend db`). For a zero-downtime **crash-consistent** snapshot, skip stopping (safe only because `pg_wal` is on the same EBS volume).

```powershell
aws ec2 create-snapshot `
  --region <REGION> `
  --volume-id <DATA_VOLUME_ID> `
  --description "aerofleet-data manual backup YYYY-MM-DD" `
  --tag-specifications "ResourceType=snapshot,Tags=[{Key=Name,Value=aerofleet-data-manual},{Key=Project,Value=AeroFleet}]"

aws ec2 wait snapshot-completed --region <REGION> --snapshot-ids <SNAPSHOT_ID>
```

If you stopped containers for an application-consistent snapshot, restart them afterward (`sudo /opt/aerofleet/deploy.sh`, or `docker compose ... start db backend frontend`).

#### B. Restore a snapshot to a new EBS volume (same-AZ requirement)

An EBS volume can only attach to an EC2 instance in the **exact same Availability Zone**. Check the target instance/subnet AZ first (`aws ec2 describe-subnets --region <REGION> --subnet-ids <SUBNET_ID> --query "Subnets[0].AvailabilityZone" --output text`), then create the volume in that AZ (EC2 automatically preserves encryption and the KMS key from an encrypted snapshot):

```powershell
aws ec2 create-volume `
  --region <REGION> `
  --snapshot-id <SNAPSHOT_ID> `
  --availability-zone <INSTANCE_AZ> `
  --volume-type gp3 `
  --tag-specifications "ResourceType=volume,Tags=[{Key=Name,Value=aerofleet-production-data},{Key=Role,Value=docker-and-postgres-data},{Key=Project,Value=AeroFleet}]"

aws ec2 wait volume-available --region <REGION> --volume-ids <NEW_VOLUME_ID>
aws ec2 describe-volumes --region <REGION> --volume-ids <NEW_VOLUME_ID> `
  --query "Volumes[0].[VolumeId,State,AvailabilityZone,Size,Encrypted]" --output table
```

#### C. Volume replacement & Terraform reconciliation

- **Duplicate `ext4` UUID warning:** Restoring a snapshot preserves the original `ext4` filesystem UUID. **Never attach both the original volume and its snapshot clone to the same EC2 instance simultaneously.**
- **Before detaching/replacing**, back up `infra/terraform/terraform.tfstate` off-machine, stop `caddy`, `docker`, and unmount `/var/lib/caddy` and `/mnt/aerofleet-data` on the host, detach the old volume, and attach `<NEW_VOLUME_ID>` as `/dev/sdf`.
- **Reconcile Terraform state before running any future `terraform apply`:** If you swap in `<NEW_VOLUME_ID>` manually, Terraform state still tracks the old volume ID (`aws_ebs_volume.data`) and attachment (`aws_volume_attachment.data`). Remove the stale state bindings (`terraform state rm aws_volume_attachment.data aws_ebs_volume.data`), import the existing volume (`terraform import aws_ebs_volume.data <NEW_VOLUME_ID>`) and attachment (`terraform import aws_volume_attachment.data /dev/sdf:<NEW_VOLUME_ID>:<INSTANCE_ID>`, matching the `hashicorp/aws` `v6.75.0` `DEVICE_NAME:VOLUME_ID:INSTANCE_ID` import ID format — see Section 7), and run `terraform plan`. Confirm **zero** unexpected creates, replacements, or destroys before running any future `terraform apply`. (Importing updates local state only; if `data_volume_size_gb` changed, update `terraform.tfvars` to match.)
- Retain the old volume/snapshot until the restored database, `/var/lib/caddy`, and HTTPS health checks are verified, then delete the old volume intentionally to stop paying for it.

### 6. Recovery After Root-Instance Loss (Preserving `aws_ebs_volume.data`)

Because `root_block_device` has `delete_on_termination = true` while `aws_ebs_volume.data` has `lifecycle { prevent_destroy = true }`, losing the EC2 host/root disk leaves the persistent data volume intact (PostgreSQL data, Docker volumes, and Caddy TLS state survive).

1. **Inspect the data volume read-only:** Confirm `data_volume_id` exists, check its AZ and state (`aws ec2 describe-volumes --region <REGION> --volume-ids <DATA_VOLUME_ID>`), and take a safety snapshot (Section 5A) before modifying anything.
2. **Confirm Availability Zone alignment:** `var.availability_zone` is explicitly pinned (no `data.aws_availability_zones.available.names[0]` fallback) and drives both `aws_subnet.public` and `aws_ebs_volume.data`. Confirm `availability_zone` in `terraform.tfvars` matches the live `aws_ebs_volume.data` AZ before planning replacement — **do not change `availability_zone` during host recovery**, because an EBS volume cannot attach across AZs.
3. **Plan replacement of only the EC2 host:**
   ```powershell
   cd infra\terraform
   terraform plan -replace=aws_instance.app -out=recover-host.tfplan
   ```
   Verify the plan replaces `aws_instance.app` (and reassociates `aws_volume_attachment.data` and `aws_eip.app`) and does **not** destroy or replace `aws_ebs_volume.data`. Apply only after review:
   ```powershell
   terraform apply recover-host.tfplan
   ```
4. **Wait for bootstrap:** Connect via `ssm_command` and confirm `/var/lib/aerofleet-bootstrap.status` reports `status=complete` (Step 3 detects the existing `ext4` signature via `blkid -p`, skips `mkfs.ext4`, mounts `/mnt/aerofleet-data`, and bind-mounts `/var/lib/caddy`).
5. **Restore `/opt/aerofleet/.env.prod` (`0600`):** Recreate it with the **exact same** `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `API_KEY_PEPPER`, and `JWT_SECRET_KEY` (plus `CORS_ALLOWED_ORIGINS` and `APP_ENV=production` / `DEBUG=false` / `FRONTEND_BIND=127.0.0.1` / `FRONTEND_PORT=8080`).
6. **Align commit SHA and start AeroFleet:** Check the live DB's `alembic_version` (or your deployment log). If a commit newer than `var.app_git_ref` had been deployed before the failure, deploy that exact commit so an older codebase does not run against a newer schema:
   ```bash
   sudo /opt/aerofleet/deploy.sh --sha <LAST_DEPLOYED_40_CHAR_SHA>
   ```
   Otherwise run `sudo /opt/aerofleet/deploy.sh`, then verify `https://<domain_name>/healthz`, `https://<domain_name>/api/v1/health/ready`, and database row counts.

### Availability Zone Pinning & Intentional AZ Changes

Changing `availability_zone` is **not** an in-place migration, and no `lifecycle { ignore_changes }` rule hides AZ drift:
- Updating `var.availability_zone` causes `terraform plan` to propose replacing `aws_subnet.public` (along with `aws_route_table_association.public`, `aws_instance.app`, `aws_volume_attachment.data`, and the `aws_eip.app` attachment) and `aws_ebs_volume.data` (which `prevent_destroy = true` blocks from accidental deletion).
- An existing EBS volume **cannot** be attached to an EC2 instance in a different Availability Zone.

To move AeroFleet to another AZ intentionally (expect downtime):
1. Take an off-instance `pg_dump` backup (Section 4A) and an encrypted EBS snapshot of `aws_ebs_volume.data` (Section 5A).
2. Create a new encrypted `gp3` EBS volume from that snapshot inside the **target AZ** (Section 5B — EC2 preserves encryption/KMS automatically).
3. Deploy the replacement infrastructure pinned to the new `availability_zone`, keeping the old volume/snapshot untouched until migration finishes. *(Because `aws_ebs_volume.data` has `prevent_destroy = true`, reconcile state deliberately via `terraform state rm` + `terraform import` after reviewing `terraform plan`, rather than disabling `prevent_destroy` blindly.)*
4. Wait for `/var/lib/aerofleet-bootstrap.status` (`status=complete`), restore `/opt/aerofleet/.env.prod` (`0600`) with matching secrets, align `deploy.sh` with the DB's `alembic_version`, verify HTTPS `/healthz`, `/api/v1/health/ready`, and row counts, and only then retire the old AZ's volume.

### 7. Protecting & Recovering Local Terraform State

`infra/terraform/versions.tf` defines **no remote backend**, so state lives locally in `infra/terraform/terraform.tfstate` (and `terraform.tfstate.backup`), both gitignored. *(Future improvement, not implemented here: configure an encrypted remote S3 backend with versioning and locking in `versions.tf`.)*

**Protection rules:**
- **Never commit** `terraform.tfstate`, `terraform.tfstate.backup`, `*.tfplan`, or `terraform.tfvars` to Git.
- After every `terraform apply` and before any `-replace`, `import`, or `destroy`, save an **encrypted off-machine copy** of `terraform.tfstate` (plus `terraform.tfvars`, kept separately from `.env.prod` runtime secrets) with restricted filesystem permissions.

**Importing vs. recreating (critical distinction):**
- **`terraform import` (CLI)** only records an **existing** AWS resource inside local `terraform.tfstate`. It does **not** create, modify, replace, or destroy anything in AWS.
- **`terraform plan`** compares your HCL configuration against the imported state read-only and reports any drift.
- **`terraform apply`** creates, updates, replaces, or destroys AWS resources to match configuration. **Do NOT run `terraform apply` to recover missing state**, and **do NOT run `terraform apply` after importing until you have reviewed a complete `terraform plan`.**

**Recovery if local `terraform.tfstate` is lost:**
1. Check `infra/terraform/terraform.tfstate.backup` and your encrypted off-machine backups first.
2. **Stop before running `terraform apply`.** Without state, `terraform apply` attempts to **recreate** every resource (VPC, SG, IAM role, EC2, EBS volume, EIP, Budget), risking name conflicts, orphaned billed resources, or a duplicate data volume instead of adopting existing infrastructure.
3. Inventory existing AWS resources read-only (filtering by `Project=AeroFleet` / `Name` tags in AWS Console or CLI), ensuring `terraform.tfvars` matches the live `aws_region`, `availability_zone`, `domain_name`, `instance_type`, `enable_ssh`, `data_volume_size_gb`, and `app_git_ref`.
4. Import each existing resource into local state using the exact `hashicorp/aws` **`v6.75.0`** CLI import ID formats below (verified against `v6.75.0` provider docs and source for [main.tf](main.tf); quote `[0]` addresses so shells do not glob them):

| Resource Address | `v6.75.0` Import Command | Notes |
| --- | --- | --- |
| `aws_vpc.main` | `terraform import aws_vpc.main <VPC_ID>` | `vpc-...` |
| `aws_internet_gateway.main` | `terraform import aws_internet_gateway.main <IGW_ID>` | `igw-...` |
| `aws_subnet.public` | `terraform import aws_subnet.public <SUBNET_ID>` | `subnet-...` |
| `aws_route_table.public` | `terraform import aws_route_table.public <ROUTE_TABLE_ID>` | `rtb-...` |
| `aws_route_table_association.public` | `terraform import aws_route_table_association.public <SUBNET_ID>/<ROUTE_TABLE_ID>` | CLI uses `/`-separated target and route-table IDs (`identity.id` uses `rtbassoc-...` in Terraform v1.12+ `import` blocks) |
| `aws_security_group.ec2` | `terraform import aws_security_group.ec2 <SECURITY_GROUP_ID>` | `sg-...` |
| `aws_vpc_security_group_ingress_rule.http` | `terraform import aws_vpc_security_group_ingress_rule.http <HTTP_SGR_ID>` | `sgr-...` (TCP 80 rule) |
| `aws_vpc_security_group_ingress_rule.https` | `terraform import aws_vpc_security_group_ingress_rule.https <HTTPS_SGR_ID>` | `sgr-...` (TCP 443 rule) |
| `aws_vpc_security_group_ingress_rule.ssh[0]` | `terraform import "aws_vpc_security_group_ingress_rule.ssh[0]" <SSH_SGR_ID>` | Only if `enable_ssh = true` (`sgr-...`, TCP 22 rule) |
| `aws_vpc_security_group_egress_rule.all_ipv4` | `terraform import aws_vpc_security_group_egress_rule.all_ipv4 <EGRESS_SGR_ID>` | `sgr-...` |
| `aws_iam_role.ec2` | `terraform import aws_iam_role.ec2 <ROLE_NAME>` | Role name (not ARN) |
| `aws_iam_role_policy_attachment.ssm` | `terraform import aws_iam_role_policy_attachment.ssm "<ROLE_NAME>/arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"` | `<role_name>/<policy_arn>` |
| `aws_iam_instance_profile.ec2` | `terraform import aws_iam_instance_profile.ec2 <INSTANCE_PROFILE_NAME>` | Profile name (not ARN) |
| `aws_key_pair.admin[0]` | `terraform import "aws_key_pair.admin[0]" <KEY_NAME>` | Only if `enable_ssh = true`. **Limitation:** AWS API omits `public_key`, so `v6.75.0` plans a replacement of `aws_key_pair.admin[0]` after import (no supported workaround) |
| `aws_ebs_volume.data` | `terraform import aws_ebs_volume.data <VOLUME_ID>` | `vol-...` |
| `aws_instance.app` | `terraform import aws_instance.app <INSTANCE_ID>` | `i-...` |
| `aws_volume_attachment.data` | `terraform import aws_volume_attachment.data /dev/sdf:<VOLUME_ID>:<INSTANCE_ID>` | Strictly `DEVICE_NAME:VOLUME_ID:INSTANCE_ID` (use EC2 API device name `/dev/sdf`, not guest `/dev/nvme*` and not internal state ID `vai-...`; Terraform v1.12+ `import` blocks also accept `identity = { device_name, volume_id, instance_id }`) |
| `aws_eip.app` | `terraform import aws_eip.app <EIP_ALLOCATION_ID>` | Allocation ID (`eipalloc-...`), not the public IPv4 address |
| `aws_budgets_budget.monthly` | `terraform import aws_budgets_budget.monthly "<ACCOUNT_ID>:<BUDGET_NAME>"` | `<account_id>:<budget_name>` |

5. **Review `terraform plan` before any apply:** Run `terraform plan` and inspect every `+ create`, `~ update`, `-/+ replace`, and `- destroy` line. Resolve any config mismatches (for example, `terraform.tfvars` values or `aws_key_pair.admin[0]` replacement warning if SSH is enabled) and confirm **zero unexpected creations, replacements, or destroys** (especially `aws_ebs_volume.data` and `aws_instance.app`) before running any future `terraform apply`. (If using declarative Terraform v1.5+/v1.12+ `import {}` blocks instead of CLI `terraform import`, run `terraform plan` first to inspect both the import actions and any planned changes before applying.)

## Budget Alerts

`aws_budgets_budget.monthly` creates a monthly USD cost budget sending emails to `budget_alert_emails` at:
- **80%** of `monthly_budget_limit_usd` (`ACTUAL`)
- **100%** of `monthly_budget_limit_usd` (`ACTUAL`)
- **100%** of `monthly_budget_limit_usd` (`FORECASTED`)

AWS Budgets are advisory notifications only and **do not automatically stop EC2 instances**. Note that budget alarms lag actual usage by several hours.

## Rough Monthly Cost Assumptions (Estimates Only — NOT Live AWS Quotes)

> **Not deployed / estimate only:** No AWS resources exist. Figures assume `730 hrs/month`, no Free Tier allowance, and `1 USD ≈ ₹93.50` (late-December 2026 range `₹91.55–₹93.85`). India-billed accounts typically add **18% GST** (shown in parentheses).

| Resource | Configuration | `us-east-1` (USD) | `ap-south-1` (USD) |
| --- | --- | ---: | ---: |
| EC2 `t3.small` (on-demand Linux, `standard` CPU credits) | 2 vCPU, 2 GiB RAM (`730h`) | ~\$15.18 | ~\$16.35 |
| Public IPv4 / Elastic IP | 1 attached IPv4 (`\$0.005/hr`) | ~\$3.65 | ~\$3.65 |
| Root EBS (`gp3`) | 30 GiB encrypted | ~\$2.40 | ~\$2.88 |
| Persistent Data EBS (`gp3`) | 20 GiB encrypted | ~\$1.60 | ~\$1.92 |
| VPC / IGW / SG / IAM / Budgets / SSM | 1 standard budget (<2 free) | \$0.00 | \$0.00 |
| **Minimum baseline (excl. DNS/snaps/egress)** | | **~\$22.83 / mo** *(~₹2,135; ~₹2,519 incl. 18% GST)* | **~\$24.80 / mo** *(~₹2,319; ~₹2,736 incl. 18% GST)* |

- **Stopped instances still incur charges:** Stopping EC2 pauses compute only; `50 GiB gp3` + Elastic IP continue billing at **~\$7.65/mo (`us-east-1`) / ~\$8.45/mo (`ap-south-1`)** pre-GST.
- Estimates exclude Route 53 hosted zones (~\$0.50/mo if used), annual domain registration (~\$12–\$15/yr for `.com`), incremental EBS snapshots (~\$0.05–\$0.055/GB-mo), outbound data transfer above the 100 GB/mo global free allowance (\$0.09/GB), and regional/FX changes.
- Dynamic `credit_specification { cpu_credits = "standard" }` eliminates `\$0.05/vCPU-hr` T3 Unlimited surplus charges (trading sustained burst speed for cost predictability).
- Using `t3.micro` reduces `us-east-1` compute to ~\$7.59/mo (~\$15.24/mo total pre-GST) but leaves very tight memory during Vite/Docker builds even with the 2 GiB swapfile.
- Attaching an Elastic IP costs the same as an auto-assigned public IPv4 on AWS (`\$0.005/hr`) while keeping DNS stable across instance stop/start.

## Cleanup / Teardown

> **Warning:** `aws_ebs_volume.data` includes `lifecycle { prevent_destroy = true }` to protect PostgreSQL data and TLS state against accidental destruction.

1. Back up PostgreSQL before destroying (`docker exec` `pg_dump` off-instance).
2. To intentionally destroy everything (including the persistent data volume), first remove or set `prevent_destroy = false` in `infra/terraform/main.tf`, then run:

```powershell
terraform destroy
```

3. Remove the DNS `A` record pointing to the released Elastic IP to prevent dangling DNS records.
