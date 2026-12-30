variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "github_repo" {
  type        = string
  description = "GitHub repository allowed to assume the CI roles, as it appears in the OIDC subject: owner/name, or owner@id/name@id when the repository uses immutable subjects."
  default     = "mstrugarevic1@120426448/aws-eks-gitops-platform@1300547921"
}

variable "github_branch" {
  type        = string
  description = "Branch allowed to assume the app CI role."
  default     = "main"
}

variable "github_environment" {
  type        = string
  description = "GitHub Environment allowed to assume the app CI role. The deploy job runs in this environment, so its OIDC subject is repo:<repo>:environment:<name>."
  default     = "dev"
}

variable "ecr_repository_name" {
  type        = string
  description = "ECR repository GitHub Actions may push to. Must match the ecr_repository_name output of the target environment, which is \"<project>-<environment>/example-app\"."
  default     = "my-platform-dev/example-app"
}

variable "role_name" {
  type        = string
  description = "Name of the IAM role GitHub Actions assumes through OIDC."
  default     = "my-platform-ecr-push"
}

variable "stack_name" {
  type        = string
  description = "\"<project>-<environment>\" of terraform/platform. The deployment role may only manage IAM resources with this prefix."
  default     = "my-platform-dev"
}

variable "plan_role_name" {
  type        = string
  description = "Name of the read-only role for terraform plan in GitHub Actions. Must not start with stack_name."
  default     = "platform-terraform-plan"
}

variable "deploy_role_name" {
  type        = string
  description = "Name of the role that applies terraform/platform. Must not start with stack_name."
  default     = "platform-terraform-deploy"
}

variable "create_github_oidc_provider" {
  type        = bool
  description = "Set to false when the account already has the GitHub OIDC provider."
  default     = true
}
