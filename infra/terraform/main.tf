locals {
  name_prefix = "${var.project_name}-${var.environment}"
  # Compact shell scripts at render time (strip blank lines, full-line # comments except
  # shebangs, and leading/trailing whitespace) while keeping repo sources readable.
  deploy_sh_compact = join("\n", [
    for line in split("\n", replace(file("${path.module}/../deploy/deploy.sh"), "\r\n", "\n")) :
    trimspace(line)
    if trimspace(line) != "" && (startswith(trimspace(line), "#!") || !startswith(trimspace(line), "#"))
  ])
  rendered_user_data_raw = templatefile("${path.module}/templates/user_data.sh.tftpl", {
    domain_name    = var.domain_name
    acme_email     = var.acme_email
    app_repo_url   = var.app_repo_url
    app_git_ref    = var.app_git_ref
    data_volume_id = aws_ebs_volume.data.id
    swap_size_gb   = var.swap_size_gb
    deploy_sh      = local.deploy_sh_compact
  })
  rendered_user_data_compact = join("\n", [
    for line in split("\n", replace(local.rendered_user_data_raw, "\r\n", "\n")) :
    trimspace(line)
    if trimspace(line) != "" && (startswith(trimspace(line), "#!") || !startswith(trimspace(line), "#"))
  ])
  rendered_user_data_base64 = base64gzip(local.rendered_user_data_compact)
  # Exact decoded byte length of the gzip payload (EC2 enforces a 16,384-byte limit
  # on user_data after base64 decoding).
  user_data_gzip_bytes = (length(local.rendered_user_data_base64) / 4) * 3 - (
    endswith(local.rendered_user_data_base64, "==") ? 2 : (endswith(local.rendered_user_data_base64, "=") ? 1 : 0)
  )
}

data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_ami" "ubuntu_24_04" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }

  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

# -----------------------------------------------------------------------------
# Minimal VPC Networking (no NAT Gateway, no ALB — keeps fixed costs minimal)
# -----------------------------------------------------------------------------

resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "${local.name_prefix}-vpc"
  }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${local.name_prefix}-igw"
  }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.public_subnet_cidr
  availability_zone       = var.availability_zone
  map_public_ip_on_launch = false

  tags = {
    Name = "${local.name_prefix}-public-subnet"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = {
    Name = "${local.name_prefix}-public-rt"
  }
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

# -----------------------------------------------------------------------------
# Security Group (HTTPS/HTTP public; SSH restricted; DB/API/Nginx never exposed)
# -----------------------------------------------------------------------------

resource "aws_security_group" "ec2" {
  name        = "${local.name_prefix}-ec2-sg"
  description = "Ingress for AeroFleet reverse proxy (HTTP/HTTPS) and optional restricted SSH. PostgreSQL (5432), FastAPI (8000), and Nginx (8080) remain private."
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${local.name_prefix}-ec2-sg"
  }
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  count = var.enable_ssh ? 1 : 0

  security_group_id = aws_security_group.ec2.id
  description       = "Restricted administrator SSH access"
  cidr_ipv4         = var.admin_ssh_cidr
  from_port         = 22
  to_port           = 22
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "http" {
  security_group_id = aws_security_group.ec2.id
  description       = "HTTP for Let's Encrypt ACME challenge and HTTPS redirect"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 80
  to_port           = 80
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  security_group_id = aws_security_group.ec2.id
  description       = "HTTPS traffic terminated by Caddy"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "all_ipv4" {
  security_group_id = aws_security_group.ec2.id
  description       = "Outbound access for OS updates, Docker pulls, Git clone, ACME, and SSM"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# -----------------------------------------------------------------------------
# Least-Privilege IAM Instance Role (SSM Session Manager only; no static keys)
# -----------------------------------------------------------------------------

data "aws_iam_policy_document" "ec2_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ec2" {
  name               = "${local.name_prefix}-ec2-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume_role.json

  tags = {
    Name = "${local.name_prefix}-ec2-role"
  }
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.ec2.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "ec2" {
  name = "${local.name_prefix}-ec2-profile"
  role = aws_iam_role.ec2.name
}

# -----------------------------------------------------------------------------
# Optional SSH Key Pair, Persistent Data EBS Volume, EC2 Host, and Elastic IP
# -----------------------------------------------------------------------------

resource "aws_key_pair" "admin" {
  count = var.enable_ssh && trimspace(var.ssh_public_key) != "" ? 1 : 0

  key_name   = "${local.name_prefix}-admin-key"
  public_key = trimspace(var.ssh_public_key)

  tags = {
    Name = "${local.name_prefix}-admin-key"
  }
}

resource "aws_ebs_volume" "data" {
  availability_zone = var.availability_zone
  size              = var.data_volume_size_gb
  type              = "gp3"
  encrypted         = true

  lifecycle {
    prevent_destroy = true
  }

  tags = {
    Name = "${local.name_prefix}-data"
    Role = "docker-and-postgres-data"
  }
}

resource "aws_instance" "app" {
  ami                    = data.aws_ami.ubuntu_24_04.id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.ec2.id]
  iam_instance_profile   = aws_iam_instance_profile.ec2.name
  key_name               = var.enable_ssh && trimspace(var.ssh_public_key) != "" ? aws_key_pair.admin[0].key_name : null
  ebs_optimized          = true

  dynamic "credit_specification" {
    for_each = (
      startswith(var.instance_type, "t2.") ||
      startswith(var.instance_type, "t3.") ||
      startswith(var.instance_type, "t3a.")
    ) ? [1] : []

    content {
      cpu_credits = "standard"
    }
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required" # Enforce IMDSv2
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_size_gb
    encrypted             = true
    delete_on_termination = true
  }

  # Gzip-compress rendered bootstrap (cloud-init decompresses gzip natively on Ubuntu 24.04)
  # to stay within EC2's 16,384-byte pre-base64 user_data limit without dropping safeguards.
  user_data_base64 = local.rendered_user_data_base64

  # Prevent template edits from implicitly replacing a running instance.
  user_data_replace_on_change = false

  lifecycle {
    # Prevent routine Canonical Ubuntu AMI refreshes (most_recent = true) from
    # forcing EC2 replacement. Perform AMI upgrades deliberately (see README.md).
    ignore_changes = [ami]

    precondition {
      condition     = local.user_data_gzip_bytes <= 16384
      error_message = "Rendered gzip-compressed user_data (${local.user_data_gzip_bytes} bytes) exceeds EC2's 16,384-byte pre-base64 limit. Externalize scripts out of user_data.sh.tftpl instead of raising this limit."
    }
  }

  tags = {
    Name = "${local.name_prefix}-host"
  }
}

resource "aws_volume_attachment" "data" {
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.data.id
  instance_id = aws_instance.app.id
}

resource "aws_eip" "app" {
  domain   = "vpc"
  instance = aws_instance.app.id

  tags = {
    Name = "${local.name_prefix}-eip"
  }
}

# -----------------------------------------------------------------------------
# AWS Budget Alert (actual 80%, actual 100%, forecasted 100%)
# -----------------------------------------------------------------------------

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name_prefix}-monthly-cost"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_limit_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = var.budget_alert_emails
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = var.budget_alert_emails
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = var.budget_alert_emails
  }
}
