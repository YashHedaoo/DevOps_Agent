variable "project" {
  description = "Name used for the cluster, ECR repository and tags."
  type        = string
  default     = "devops-agent"
}

variable "region" {
  description = "AWS region."
  type        = string
  default     = "ap-south-1" # Mumbai
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version. Check the EKS calendar: versions past standard support cost 6x more."
  type        = string
  default     = "1.36"
}

variable "github_repo" {
  description = "GitHub repository allowed to push images, as OWNER/REPO."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repo))
    error_message = "github_repo must look like OWNER/REPO."
  }
}

variable "create_github_oidc_provider" {
  description = "Set to false if your AWS account already has the token.actions.githubusercontent.com OIDC provider."
  type        = bool
  default     = true
}

variable "cluster_endpoint_public_access_cidrs" {
  description = "CIDRs allowed to reach the EKS API. Set this to your own IP (x.x.x.x/32)."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "node_instance_types" {
  description = "Instance types for the managed node group."
  type        = list(string)
  default     = ["t3.medium"]
}

variable "node_desired_size" {
  type    = number
  default = 2
}
