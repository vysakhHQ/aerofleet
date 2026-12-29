mock_provider "aws" {}

override_data {
  target = data.aws_availability_zones.available
  values = {
    names = ["us-east-1a", "us-east-1b"]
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
  availability_zone   = "us-east-1a"
  domain_name         = "aerofleet.example.com"
  acme_email          = "ops@example.com"
  app_git_ref         = "59e4ab201234567890abcdef1234567890abcdef"
  budget_alert_emails = ["ops@example.com"]
}

run "t3_small_uses_standard_cpu_credits" {
  command = plan

  variables {
    instance_type = "t3.small"
  }

  assert {
    condition     = length(aws_instance.app.credit_specification) == 1 && aws_instance.app.credit_specification[0].cpu_credits == "standard"
    error_message = "Expected t3.small to configure exactly one credit_specification with cpu_credits = \"standard\"."
  }
}

run "m6i_large_omits_credit_specification" {
  command = plan

  variables {
    instance_type = "m6i.large"
  }

  assert {
    condition     = length(aws_instance.app.credit_specification) == 0
    error_message = "Expected non-burstable m6i.large to omit credit_specification."
  }
}
