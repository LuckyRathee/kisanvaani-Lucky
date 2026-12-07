terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # State is local by default. For a real deployment, keep it in an encrypted
  # S3 bucket instead: it holds the generated database passwords.
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project = "kisanvaani"
    }
  }
}
