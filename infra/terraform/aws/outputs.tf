output "address" {
  description = "Point the domain's A record here."
  value       = aws_eip.app.public_ip
}

output "url" {
  value = var.domain != "" ? "https://${var.domain}" : "http://${aws_eip.app.public_ip}"
}

output "shell" {
  description = "A shell on the VM, without SSH."
  value       = "aws ssm start-session --region ${var.region} --target ${aws_instance.app.id}"
}

output "demo_pin" {
  description = "Read it with: terraform output -raw demo_pin"
  value       = random_password.demo_pin.result
  sensitive   = true
}
