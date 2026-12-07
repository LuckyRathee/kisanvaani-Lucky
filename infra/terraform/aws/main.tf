# One VM in Mumbai running the same `docker compose up` as a laptop, with Caddy
# in front for HTTPS. Nothing here is applied yet; `terraform validate` runs in
# CI. See the README's "Hosting" section for why one VM and what it costs.

data "aws_caller_identity" "me" {}

# Ubuntu 24.04, the current image Canonical publishes for this region
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# ---------------------------------------------------------------------------
# Secrets. Generated here and kept in Parameter Store; the VM reads them at
# boot into its .env. The Sarvam key is created by hand (see variables.tf).
# ---------------------------------------------------------------------------
resource "random_password" "postgres" {
  length  = 32
  special = false
}

resource "random_password" "app_db" {
  length  = 32
  special = false
}

resource "random_password" "jwt" {
  length  = 64
  special = false
}

resource "random_password" "demo_pin" {
  length  = 6
  special = false
  upper   = false
  lower   = false
}

locals {
  secrets = {
    postgres_password = random_password.postgres.result
    app_db_password   = random_password.app_db.result
    jwt_secret        = random_password.jwt.result
    demo_pin          = random_password.demo_pin.result
  }
}

resource "aws_ssm_parameter" "secret" {
  for_each = local.secrets
  name     = "/kisanvaani/${each.key}"
  type     = "SecureString"
  value    = each.value
}

# ---------------------------------------------------------------------------
# The VM's permissions: read its own parameters, and Session Manager instead
# of SSH, so no port 22 and no keys to look after.
# ---------------------------------------------------------------------------
resource "aws_iam_role" "vm" {
  name = "kisanvaani-vm"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "session_manager" {
  role       = aws_iam_role.vm.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "read_parameters" {
  name = "read-kisanvaani-parameters"
  role = aws_iam_role.vm.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["ssm:GetParameter"]
      Resource = "arn:aws:ssm:${var.region}:${data.aws_caller_identity.me.account_id}:parameter/kisanvaani/*"
    }]
  })
}

resource "aws_iam_instance_profile" "vm" {
  name = "kisanvaani-vm"
  role = aws_iam_role.vm.name
}

# ---------------------------------------------------------------------------
# Network: only the web ports are open. Postgres, the services and the
# gateway's own port stay inside the VM.
# ---------------------------------------------------------------------------
resource "aws_security_group" "web" {
  name        = "kisanvaani-web"
  description = "HTTP and HTTPS only"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "HTTP (redirects to HTTPS when a domain is set)"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    description = "Sarvam, GitHub, Docker Hub, the model download"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "app" {
  ami                    = data.aws_ssm_parameter.ubuntu.value
  instance_type          = var.instance_type
  subnet_id              = data.aws_subnets.default.ids[0]
  vpc_security_group_ids = [aws_security_group.web.id]
  iam_instance_profile   = aws_iam_instance_profile.vm.name

  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    region               = var.region
    repo_url             = var.repo_url
    git_ref              = var.git_ref
    site                 = var.domain != "" ? var.domain : ":80"
    sarvam_key_parameter = var.sarvam_key_parameter
  })
  user_data_replace_on_change = true

  metadata_options {
    http_tokens = "required" # IMDSv2 only
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = var.disk_gb
    encrypted   = true
    tags = {
      Name     = "kisanvaani"
      Snapshot = "daily"
    }
  }

  tags = {
    Name = "kisanvaani"
  }

  depends_on = [aws_ssm_parameter.secret]
}

# a fixed address, so the domain's DNS record survives a stop and start
resource "aws_eip" "app" {
  instance = aws_instance.app.id
  domain   = "vpc"
}

# ---------------------------------------------------------------------------
# Daily snapshots of the disk: tickets, their photos and the expert replies
# exist only in this Postgres.
# ---------------------------------------------------------------------------
resource "aws_iam_role" "snapshots" {
  name = "kisanvaani-snapshots"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "dlm.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "snapshots" {
  role       = aws_iam_role.snapshots.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSDataLifecycleManagerServiceRole"
}

resource "aws_dlm_lifecycle_policy" "daily" {
  description        = "kisanvaani daily disk snapshots"
  execution_role_arn = aws_iam_role.snapshots.arn
  state              = "ENABLED"

  policy_details {
    resource_types = ["VOLUME"]
    target_tags = {
      Snapshot = "daily"
    }

    schedule {
      name = "daily"
      create_rule {
        interval      = 24
        interval_unit = "HOURS"
        times         = ["21:30"] # 3 AM in India
      }
      retain_rule {
        count = var.snapshot_days
      }
      copy_tags = true
    }
  }
}
