terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.28"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile

  # Terraform stops if these credentials belong to any other account.
  allowed_account_ids = [var.aws_account_id]

  default_tags {
    tags = { Project = local.name }
  }
}
