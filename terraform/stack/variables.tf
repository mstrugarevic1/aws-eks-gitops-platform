variable "project" {
  type        = string
  description = "Short project slug used for AWS resource names. Must match PROJECT in the Makefile."
}

variable "environment" {
  type        = string
  description = "Environment name."
}

variable "aws_region" {
  type = string
}

variable "aws_account_id" {
  description = "Expected AWS account ID for this environment."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "aws_account_id must be a 12-digit AWS account ID."
  }
}

variable "deployment_role_arn" {
  description = "IAM role Terraform assumes in the target AWS account."
  type        = string
}

variable "assume_deployment_role" {
  description = "Set to false in GitHub Actions, which already runs as the plan or deployment role."
  type        = bool
  default     = true
}

variable "azs" {
  type        = list(string)
  description = "Availability zones for this environment."
}

variable "vpc_cidr" {
  type = string
}

variable "public_subnet_cidrs" {
  type = list(string)
}

variable "private_subnet_cidrs" {
  type = list(string)
}

variable "database_subnet_cidrs" {
  type        = list(string)
  description = "Isolated database subnet CIDRs. One per availability zone."
}

variable "nat_gateway_strategy" {
  type        = string
  description = "Use single for cost-sensitive environments or per_az for higher availability."
}

variable "node_desired_size" {
  type = number
}

variable "node_min_size" {
  type = number
}

variable "node_max_size" {
  type = number
}

variable "eks_public_access_cidrs" {
  type        = list(string)
  description = "CIDRs allowed to reach the public EKS API endpoint. Sensitive because plans are public in GitHub Actions."
  sensitive   = true

  validation {
    condition     = alltrue([for c in var.eks_public_access_cidrs : can(cidrnetmask(c))])
    error_message = "eks_public_access_cidrs must contain only valid CIDR blocks."
  }

  # An empty list would make EKS use its default, 0.0.0.0/0.
  validation {
    condition     = length(var.eks_public_access_cidrs) > 0
    error_message = "eks_public_access_cidrs must contain at least one CIDR block."
  }

  validation {
    condition     = !anytrue([for c in var.eks_public_access_cidrs : endswith(c, "/0")])
    error_message = "eks_public_access_cidrs must not open the EKS API to the whole internet."
  }
}

variable "rds_instance_class" {
  type = string
}

variable "rds_allocated_storage" {
  type = number
}

variable "rds_backup_retention_days" {
  type = number
}

variable "rds_username" {
  type = string
}

variable "rds_multi_az" {
  type = bool
}

variable "rds_deletion_protection" {
  type = bool
}

variable "rds_skip_final_snapshot" {
  type = bool
}

variable "alarm_email" {
  type        = string
  description = "Email address to notify on CloudWatch alarms. Leave empty to skip the email subscription. Sensitive because plans are public in GitHub Actions."
  sensitive   = true
}

variable "tags" {
  type        = map(string)
  description = "Additional AWS tags."
  default     = {}
}

variable "kubernetes_version" {
  type        = string
  description = "EKS Kubernetes control plane version. Check that the Karpenter version in gitops/base/components.json supports it."
}

variable "node_instance_types" {
  type        = list(string)
  description = "Managed node group instance types."
}

variable "rds_db_name" {
  type        = string
  description = "Initial PostgreSQL database created on the instance."
}

variable "ecr_force_delete" {
  type        = bool
  description = "Delete the ECR repository on destroy even if it still holds images."
}

variable "app_secret_recovery_days" {
  type        = number
  description = "Secrets Manager recovery window for the application secret. 0 deletes immediately for disposable environments; 7-30 keeps a recovery window."
}

variable "cluster_admin_role_arns" {
  type        = list(string)
  description = "IAM roles with full access to the cluster. Do not list deployment_role_arn: the cluster creator already has access."
  default     = []

  validation {
    condition     = alltrue([for arn in var.cluster_admin_role_arns : can(regex("^arn:aws:iam::[0-9]{12}:role/", arn))])
    error_message = "cluster_admin_role_arns must contain IAM role ARNs."
  }
}

variable "cluster_viewer_role_arns" {
  type        = list(string)
  description = "IAM roles with read-only access to the cluster, without Secrets."
  default     = []

  validation {
    condition     = alltrue([for arn in var.cluster_viewer_role_arns : can(regex("^arn:aws:iam::[0-9]{12}:role/", arn))])
    error_message = "cluster_viewer_role_arns must contain IAM role ARNs."
  }
}

# Latest versions for each Kubernetes version:
# https://docs.aws.amazon.com/eks/latest/userguide/eks-add-ons.html
variable "eks_addon_versions" {
  type = object({
    vpc_cni    = string
    kube_proxy = string
    coredns    = string
  })
  description = "Versions of the core EKS add-ons. Update them together with kubernetes_version."
  default = {
    vpc_cni    = "v1.23.2-eksbuild.12"
    kube_proxy = "v1.35.3-eksbuild.81"
    coredns    = "v1.14.7-eksbuild.35"
  }
}

variable "hosted_zone_name" {
  type        = string
  description = "Existing public Route 53 zone in the target account, for example example.com. Terraform never creates or deletes it."
}

variable "app_domain_name" {
  type        = string
  description = "Domain name of the application inside hosted_zone_name, for example app.dev.example.com."
}
