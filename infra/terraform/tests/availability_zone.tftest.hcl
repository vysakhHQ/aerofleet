mock_provider "aws" {}

override_data {
  target = data.aws_availability_zones.available
  values = {
    names = ["us-east-1a", "us-east-1b", "us-east-1c"]
  }
}

override_data {
  target = data.aws_iam_policy_document.ec2_assume_role
  values = {
    json = "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Principal\":{\"Service\":\"ec2.amazonaws.com\"},\"Action\":\"sts:AssumeRole\"}]}"
  }
}

override_data {
  target = data.aws_ami.ubuntu_24_04
  values = {
    id = "ami-00000000000000001"
  }
}

variables {
  aws_region          = "us-east-1"
  availability_zone   = "us-east-1b"
  domain_name         = "aerofleet.example.com"
  acme_email          = "ops@example.com"
  app_git_ref         = "59e4ab201234567890abcdef1234567890abcdef"
  budget_alert_emails = ["ops@example.com"]
}

run "uses_configured_non_first_az_consistently" {
  command = apply

  # Explicitly selects the SECOND available AZ (us-east-1b), proving no
  # implicit fallback to data.aws_availability_zones.available.names[0] (us-east-1a).
  assert {
    condition     = aws_subnet.public.availability_zone == "us-east-1b"
    error_message = "Expected aws_subnet.public to use var.availability_zone (us-east-1b), not names[0]."
  }

  assert {
    condition     = aws_ebs_volume.data.availability_zone == "us-east-1b"
    error_message = "Expected aws_ebs_volume.data to use var.availability_zone (us-east-1b)."
  }

  assert {
    condition     = aws_instance.app.subnet_id == aws_subnet.public.id
    error_message = "Expected aws_instance.app to stay in aws_subnet.public (same AZ)."
  }

  assert {
    condition     = aws_volume_attachment.data.volume_id == aws_ebs_volume.data.id && aws_volume_attachment.data.instance_id == aws_instance.app.id
    error_message = "Expected aws_volume_attachment.data to attach the pinned-AZ volume to aws_instance.app."
  }

  assert {
    condition     = output.availability_zone == "us-east-1b"
    error_message = "Expected availability_zone output to expose the pinned AZ (us-east-1b)."
  }
}

run "uses_non_first_az_in_other_region" {
  command = plan

  override_data {
    target = data.aws_availability_zones.available
    values = {
      names = ["eu-west-1a", "eu-west-1c"]
    }
  }

  variables {
    aws_region        = "eu-west-1"
    availability_zone = "eu-west-1c"
  }

  assert {
    condition     = aws_subnet.public.availability_zone == "eu-west-1c" && aws_ebs_volume.data.availability_zone == "eu-west-1c"
    error_message = "Expected subnet and EBS volume to use eu-west-1c consistently."
  }
}

run "rejects_empty_availability_zone" {
  command = plan

  variables {
    availability_zone = ""
  }

  expect_failures = [var.availability_zone]
}

run "rejects_placeholder_availability_zone" {
  command = plan

  variables {
    availability_zone = "CHANGE_ME_AVAILABILITY_ZONE"
  }

  expect_failures = [var.availability_zone]
}

run "rejects_wrong_region_availability_zone" {
  command = plan

  variables {
    aws_region        = "us-east-1"
    availability_zone = "us-west-2a"
  }

  expect_failures = [var.availability_zone]
}

run "rejects_malformed_availability_zone" {
  command = plan

  variables {
    aws_region        = "us-east-1"
    availability_zone = "us-east-11a"
  }

  expect_failures = [var.availability_zone]
}

run "rejects_unavailable_availability_zone" {
  command = plan

  variables {
    aws_region        = "us-east-1"
    availability_zone = "us-east-1z"
  }

  expect_failures = [var.availability_zone]
}

run "ami_refresh_keeps_instance_without_hiding_az" {
  command = apply

  override_data {
    target = data.aws_ami.ubuntu_24_04
    values = {
      id = "ami-00000000000000002"
    }
  }

  assert {
    condition     = aws_instance.app.ami == "ami-00000000000000001" && aws_instance.app.id == run.uses_configured_non_first_az_consistently.instance_id
    error_message = "Expected existing ignore_changes = [ami] lifecycle protection to stay intact."
  }
}
