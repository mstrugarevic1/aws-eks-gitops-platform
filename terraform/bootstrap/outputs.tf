output "state_bucket" {
  description = "Set this as the TF_STATE_BUCKET GitHub repository variable."
  value       = aws_s3_bucket.state.id
}

output "ecr_push_role_arn" {
  description = "Set this as the AWS_ECR_PUSH_ROLE_ARN variable of the GitHub Environment."
  value       = aws_iam_role.ecr_push.arn
}

output "terraform_plan_role_arn" {
  description = "Set this as the TF_PLAN_ROLE_ARN GitHub repository variable."
  value       = aws_iam_role.terraform_plan.arn
}

output "terraform_deploy_role_arn" {
  description = "Set this as the TF_DEPLOY_ROLE_ARN GitHub repository variable and as deployment_role_arn in dev.tfvars."
  value       = aws_iam_role.terraform_deploy.arn
}
