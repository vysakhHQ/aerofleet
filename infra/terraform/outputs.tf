output "vpc_id" {
  description = "ID of the AeroFleet VPC."
  value       = aws_vpc.main.id
}

output "public_subnet_id" {
  description = "ID of the public subnet hosting the EC2 instance."
  value       = aws_subnet.public.id
}

output "availability_zone" {
  description = "Pinned AWS Availability Zone hosting the public subnet, EC2 instance, and persistent EBS data volume."
  value       = aws_subnet.public.availability_zone
}

output "security_group_id" {
  description = "ID of the EC2 security group."
  value       = aws_security_group.ec2.id
}

output "instance_id" {
  description = "ID of the AeroFleet EC2 host."
  value       = aws_instance.app.id
}

output "elastic_ip" {
  description = "Stable Elastic IPv4 address for the DNS A record."
  value       = aws_eip.app.public_ip
}

output "data_volume_id" {
  description = "ID of the encrypted persistent EBS volume holding Docker/PostgreSQL and Caddy TLS state."
  value       = aws_ebs_volume.data.id
}

output "iam_role_arn" {
  description = "ARN of the least-privilege EC2 IAM instance role."
  value       = aws_iam_role.ec2.arn
}

output "budget_name" {
  description = "Name of the monthly AWS Budgets alert."
  value       = aws_budgets_budget.monthly.name
}

output "application_url" {
  description = "Expected HTTPS URL once DNS points to elastic_ip and deploy.sh has completed."
  value       = "https://${var.domain_name}"
}

output "dns_record_instruction" {
  description = "DNS record to configure before starting Caddy certificate issuance."
  value       = "Create an A record: ${var.domain_name} -> ${aws_eip.app.public_ip}"
}

output "ssh_command" {
  description = "SSH command only when enable_ssh is true and ssh_public_key is configured (null in the default SSM-only configuration)."
  value       = var.enable_ssh && trimspace(var.ssh_public_key) != "" ? "ssh ubuntu@${aws_eip.app.public_ip}" : null
}

output "ssm_command" {
  description = "Default keyless AWS Systems Manager Session Manager command (requires AWS CLI v2, Session Manager plugin, and caller ssm:StartSession permission)."
  value       = "aws ssm start-session --target ${aws_instance.app.id} --region ${var.aws_region}"
}

output "admin_access_mode" {
  description = "Active administrative access mode for the EC2 host."
  value       = var.enable_ssh ? "ssm-and-restricted-ssh" : "ssm-only"
}
