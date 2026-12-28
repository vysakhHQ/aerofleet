# AeroFleet AWS Deployment (Terraform — Milestone 8)

Minimal, cost-conscious AWS EC2 deployment reusing the existing AeroFleet production Docker Compose stack (`docker-compose.yml` + `docker-compose.prod.yml`) behind **Caddy** for automated Let's Encrypt HTTPS termination.

## Architecture

- **Networking:** Dedicated VPC (`10.20.0.0/16`), one public subnet (`10.20.1.0/24`), Internet Gateway, and public route table. **No NAT Gateway, no ALB, and no RDS** to avoid high fixed monthly costs.
- **Compute:** Single Ubuntu 24.04 LTS (`x86_64`) EC2 instance (default `t3.small`, 2 vCPU / 2 GiB RAM, IMDSv2 enforced, encrypted `gp3` root volume) with a **stable Elastic IP** for DNS.
- **Persistent storage:** Separate encrypted `gp3` EBS data volume (default `20` GiB, `lifecycle { prevent_destroy = true }`) mounted at `/mnt/aerofleet-data` holding Docker's `data-root` (including the `postgres_data` named volume) and Caddy's `/var/lib/caddy` Let's Encrypt state.
- **Security group:**
  - `TCP 443` and `TCP 80` (`0.0.0.0/0`): HTTPS traffic and Let's Encrypt HTTP-01 / HTTP→HTTPS redirect.
  - `TCP 22` (`var.admin_ssh_cidr` only, optional via `enable_ssh = false`): `0.0.0.0/0` and CIDRs broader than `/16` are rejected.
  - **PostgreSQL (`5432`), FastAPI (`8000`), and Nginx (`8080`) are never exposed publicly.**
- **IAM:** Least-privilege EC2 instance role attached only to `AmazonSSMManagedInstanceCore` (enables keyless AWS Systems Manager Session Manager access; no static AWS keys stored on the instance).
- **TLS / Reverse Proxy:** Caddy runs on the EC2 host (`:80` / `:443`), manages Let's Encrypt certificate issuance and renewal automatically, sends HSTS, and proxies HTTP and WebSocket traffic to `http://127.0.0.1:8080` (`aerofleet-frontend-1` Nginx, which proxies `/api/` and `/api/v1/ws/` to `backend:8000`).
- **Budget guard:** Monthly AWS Budgets cost alert (default `$25/month`) notifying `var.budget_alert_emails` at **80% actual**, **100% actual**, and **100% forecasted**.

## Prerequisites

- **Terraform** `>= 1.10, < 2.0` (`hashicorp/aws ~> 6.75`).
- **AWS CLI v2** configured with credentials/profile permitted to manage VPC, EC2, EBS, IAM instance profiles, and AWS Budgets (and SSM Session Manager plugin if connecting without SSH).
- A **domain name** whose DNS `A` record you control.
- An **OpenSSH public key** (optional if `enable_ssh = false` and using SSM only).

> **Note:** On this deployment model, Terraform state is local by default (`terraform.tfstate`, ignored by Git). For team use, configure an encrypted remote S3 backend with locking in `versions.tf` before running `terraform init`.

## Deployment Steps

### 1. Configure variables

```powershell
cd infra\terraform
Copy-Item terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars` (gitignored — never commit it) with:
- Your public IP in `admin_ssh_cidr` (for example, `x.x.x.x/32`) and optional `ssh_public_key` (public key only).
- Your bare FQDN in `domain_name` (no `https://`).
- Real email addresses in `acme_email` and `budget_alert_emails`.
- Desired `aws_region`, `instance_type`, and `monthly_budget_limit_usd`.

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

### 4. Configure DNS (required before Let's Encrypt issuance)

Create an **`A` record** pointing `domain_name` to the `elastic_ip` output (see `dns_record_instruction` output), and verify resolution:

```powershell
Resolve-DnsName <domain_name> -Type A
```

Wait for bootstrap completion on the instance (`/var/log/aerofleet-bootstrap.log`).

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

Upload it to `/opt/aerofleet/.env.prod` over SSH (or write it during an SSM session) and restrict permissions:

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

`deploy.sh` verifies `/opt/aerofleet/.env.prod` exists, has `0600`/`0400` permissions, and contains no `CHANGE_ME` placeholders, then runs `docker compose --env-file /opt/aerofleet/.env.prod -f docker-compose.yml -f docker-compose.prod.yml up -d --build --remove-orphans` and checks `http://127.0.0.1:8080/healthz` and `/api/v1/health/ready`.

For subsequent updates after pushing to `main`:

```bash
sudo /opt/aerofleet/deploy.sh --pull
```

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

## Budget Alerts

`aws_budgets_budget.monthly` creates a monthly USD cost budget sending emails to `budget_alert_emails` at:
- **80%** of `monthly_budget_limit_usd` (`ACTUAL`)
- **100%** of `monthly_budget_limit_usd` (`ACTUAL`)
- **100%** of `monthly_budget_limit_usd` (`FORECASTED`)

AWS Budgets are advisory notifications only and **do not automatically stop EC2 instances**. Note that budget alarms lag actual usage by several hours.

## Rough Monthly Cost Assumptions (`us-east-1`, 730 hrs/month)

| Resource | Configuration | Est. Monthly Cost |
| --- | --- | --- |
| EC2 `t3.small` (on-demand Linux) | 2 vCPU, 2 GiB RAM | ~\$15.18 |
| Public IPv4 / Elastic IP | 1 attached IPv4 (`\$0.005/hr`) | ~\$3.65 |
| Root EBS (`gp3`) | 30 GiB encrypted | ~\$2.40 |
| Persistent Data EBS (`gp3`) | 20 GiB encrypted | ~\$1.60 |
| VPC / IGW / SG / IAM / Budgets | 1 budget (<2 free tier) | \$0.00 |
| **Baseline total (excl. egress/DNS)** | | **~\$22.83 / month** |

- Estimates exclude Route 53 hosted zones (~\$0.50/mo if used), outbound data transfer above the AWS free tier, snapshots, and regional pricing differences.
- Using `t3.micro` reduces compute to ~\$7.59/mo (~$15.24/mo total) but leaves very tight memory during Vite/Docker builds even with the 2 GiB swapfile.
- Attaching an Elastic IP costs the same as an auto-assigned public IPv4 on AWS (`\$0.005/hr`) while keeping DNS stable across instance stop/start.

## Cleanup / Teardown

> **Warning:** `aws_ebs_volume.data` includes `lifecycle { prevent_destroy = true }` to protect PostgreSQL data and TLS state against accidental destruction.

1. Back up PostgreSQL before destroying (`docker exec` `pg_dump` off-instance).
2. To intentionally destroy everything (including the persistent data volume), first remove or set `prevent_destroy = false` in `infra/terraform/main.tf`, then run:

```powershell
terraform destroy
```

3. Remove the DNS `A` record pointing to the released Elastic IP to prevent dangling DNS records.
