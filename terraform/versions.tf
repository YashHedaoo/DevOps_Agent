terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.59, < 7.0"
    }
  }

  # Local state is fine to start. For a team setup, store state in S3
  # (Terraform 1.10+ locks natively in S3, no DynamoDB table needed):
  #
  # backend "s3" {
  #   bucket       = "my-tfstate-bucket"
  #   key          = "devops-agent/terraform.tfstate"
  #   region       = "ap-south-1"
  #   encrypt      = true
  #   use_lockfile = true
  # }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = var.project
      ManagedBy = "terraform"
    }
  }
}
