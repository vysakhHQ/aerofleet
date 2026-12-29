variable "aws_region" {
  description = "AWS region for deploying AeroFleet resources."
  type        = string
  default     = "us-east-1"

  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]+$", var.aws_region))
    error_message = "aws_region must be a valid AWS region identifier (for example, us-east-1)."
  }
}

variable "availability_zone" {
  description = "Required explicit AWS Availability Zone inside aws_region for the public subnet, EC2 host, and encrypted EBS data volume (no default; avoids implicit selection of available.names[0])."
  type        = string

  validation {
    condition = (
      can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]+[a-z]$", var.availability_zone)) &&
      startswith(var.availability_zone, var.aws_region) &&
      length(var.availability_zone) == length(var.aws_region) + 1
    )
    error_message = "availability_zone must be an explicit, non-empty AWS Availability Zone inside aws_region (for example, us-east-1a for us-east-1; no empty values, placeholders, or cross-region zones)."
  }

  validation {
    condition     = contains(data.aws_availability_zones.available.names, var.availability_zone)
    error_message = "availability_zone must be one of the currently available Availability Zones in aws_region (${join(", ", data.aws_availability_zones.available.names)})."
  }
}

variable "environment" {
  description = "Deployment environment label used for naming and tags."
  type        = string
  default     = "production"

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be either staging or production."
  }
}

variable "project_name" {
  description = "Short lowercase prefix used to name AWS resources."
  type        = string
  default     = "aerofleet"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.project_name))
    error_message = "project_name must be lowercase alphanumeric/hyphens and 2-21 characters long."
  }
}

variable "vpc_cidr" {
  description = "CIDR block for the dedicated AeroFleet VPC."
  type        = string
  default     = "10.20.0.0/16"

  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0))
    error_message = "vpc_cidr must be a valid IPv4 CIDR block."
  }
}

variable "public_subnet_cidr" {
  description = "CIDR block for the public subnet hosting the AeroFleet EC2 instance."
  type        = string
  default     = "10.20.1.0/24"

  validation {
    condition     = can(cidrhost(var.public_subnet_cidr, 0))
    error_message = "public_subnet_cidr must be a valid IPv4 CIDR block."
  }
}

variable "instance_type" {
  description = "Low-cost x86_64 EC2 instance type (matches the Ubuntu 24.04 amd64 AMI). Recommended minimum: t3.small (2 GiB RAM) for Docker builds."
  type        = string
  default     = "t3.small"

  validation {
    condition     = can(regex("^[a-z][0-9][a-z]?[a-z]?\\.[a-z0-9]+$", var.instance_type)) && !startswith(var.instance_type, "t4g.")
    error_message = "instance_type must be a valid x86_64 EC2 instance type (ARM families such as t4g.* do not match the amd64 AMI)."
  }
}

variable "root_volume_size_gb" {
  description = "Size of the encrypted gp3 root EBS volume in GiB."
  type        = number
  default     = 30

  validation {
    condition     = var.root_volume_size_gb >= 20 && var.root_volume_size_gb <= 200
    error_message = "root_volume_size_gb must be between 20 and 200 GiB."
  }
}

variable "data_volume_size_gb" {
  description = "Size of the separate encrypted gp3 persistent EBS volume (Docker volumes / PostgreSQL data and Caddy TLS state) in GiB."
  type        = number
  default     = 20

  validation {
    condition     = var.data_volume_size_gb >= 10 && var.data_volume_size_gb <= 500
    error_message = "data_volume_size_gb must be between 10 and 500 GiB."
  }
}

variable "swap_size_gb" {
  description = "Swapfile size in GiB created during bootstrap to cushion Docker image builds on small EC2 instances (0 disables swap)."
  type        = number
  default     = 2

  validation {
    condition     = var.swap_size_gb >= 0 && var.swap_size_gb <= 8 && floor(var.swap_size_gb) == var.swap_size_gb
    error_message = "swap_size_gb must be an integer between 0 and 8."
  }
}

variable "enable_ssh" {
  description = "When true, opens TCP 22 from admin_ssh_cidr and registers ssh_public_key. Disabled by default in favor of keyless AWS SSM Session Manager."
  type        = bool
  default     = false
}

variable "admin_ssh_cidr" {
  description = "Restricted administrator IPv4 CIDR allowed to reach SSH (TCP 22) when enable_ssh is true (prefer a single /32 address). Leave empty when SSH is disabled. Open CIDRs broader than /16 and 0.0.0.0/0 are rejected."
  type        = string
  default     = ""

  validation {
    condition     = !var.enable_ssh || trimspace(var.admin_ssh_cidr) != ""
    error_message = "admin_ssh_cidr must be set to a restricted IPv4 CIDR (for example, 203.0.113.10/32) when enable_ssh is true."
  }

  validation {
    condition = trimspace(var.admin_ssh_cidr) == "" || (
      can(regex("^[0-9]+(\\.[0-9]+){3}/[0-9]+$", var.admin_ssh_cidr)) &&
      can(cidrhost(var.admin_ssh_cidr, 0)) &&
      var.admin_ssh_cidr != "0.0.0.0/0" &&
      tonumber(split("/", var.admin_ssh_cidr)[1]) >= 16
    )
    error_message = "admin_ssh_cidr must be a valid IPv4 CIDR with prefix /16 or narrower (prefer /32). 0.0.0.0/0 is forbidden."
  }
}

variable "ssh_public_key" {
  description = "OpenSSH public key required when enable_ssh is true (leave empty when SSH is disabled). Never pass a private key."
  type        = string
  default     = ""

  validation {
    condition     = trimspace(var.ssh_public_key) == "" || !strcontains(var.ssh_public_key, "PRIVATE KEY")
    error_message = "ssh_public_key must be a public key, never a private key."
  }

  validation {
    condition     = !var.enable_ssh || trimspace(var.ssh_public_key) != ""
    error_message = "ssh_public_key must be set to a valid OpenSSH public key when enable_ssh is true."
  }

  validation {
    condition = trimspace(var.ssh_public_key) == "" || can(
      regex(
        "^(ssh-(ed25519|rsa|dss)|ecdsa-sha2-nistp(256|384|521)|sk-(ssh-ed25519|ecdsa-sha2-nistp256)@openssh\\.com)\\s+[A-Za-z0-9+/=]+(\\s+.*)?$",
        trimspace(var.ssh_public_key)
      )
    )
    error_message = "ssh_public_key must be a valid single-line OpenSSH public key (for example, ssh-ed25519 AAAA... user@host)."
  }
}

variable "domain_name" {
  description = "Fully qualified domain name (FQDN) pointed to the Elastic IP for HTTPS and Let's Encrypt certificate issuance (for example, aerofleet.example.com)."
  type        = string

  validation {
    condition = (
      can(regex("^([a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?\\.)+[a-zA-Z]{2,}$", var.domain_name)) &&
      !strcontains(upper(var.domain_name), "CHANGE_ME")
    )
    error_message = "domain_name must be a bare FQDN without scheme, path, or CHANGE_ME placeholders."
  }
}

variable "acme_email" {
  description = "Email address provided to Let's Encrypt / Caddy for certificate expiration and operational notices."
  type        = string

  validation {
    condition = (
      can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.acme_email)) &&
      !strcontains(upper(var.acme_email), "CHANGE_ME")
    )
    error_message = "acme_email must be a valid email address without CHANGE_ME placeholders."
  }
}

variable "app_repo_url" {
  description = "HTTPS Git URL cloned into /opt/aerofleet/app during bootstrap."
  type        = string
  default     = "https://github.com/vysakhHQ/aerofleet.git"

  validation {
    condition     = startswith(var.app_repo_url, "https://")
    error_message = "app_repo_url must use https://."
  }
}

variable "app_git_ref" {
  description = "Immutable full 40-character lowercase hexadecimal Git commit SHA deployed to /opt/aerofleet/app in detached HEAD mode (no moving branches or tags)."
  type        = string

  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.app_git_ref))
    error_message = "app_git_ref must be a full 40-character lowercase hexadecimal Git commit SHA (no branch names, tags, or CHANGE_ME placeholders)."
  }
}

variable "monthly_budget_limit_usd" {
  description = "Monthly AWS Budgets cost threshold in USD."
  type        = number
  default     = 25

  validation {
    condition     = var.monthly_budget_limit_usd > 0 && var.monthly_budget_limit_usd <= 500
    error_message = "monthly_budget_limit_usd must be greater than 0 and at most 500 USD."
  }
}

variable "budget_alert_emails" {
  description = "Email recipients notified when AWS monthly actual or forecasted cost crosses budget thresholds."
  type        = list(string)

  validation {
    condition = (
      length(var.budget_alert_emails) > 0 &&
      alltrue([
        for email in var.budget_alert_emails :
        can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", email)) && !strcontains(upper(email), "CHANGE_ME")
      ])
    )
    error_message = "budget_alert_emails must contain at least one valid email address without CHANGE_ME placeholders."
  }
}
