output "ecr_push_role_arn" {
  description = "Set this as the AWS_ECR_PUSH_ROLE_ARN variable of the GitHub Environment."
  value       = aws_iam_role.ecr_push.arn
}

output "oidc_provider_arn" {
  value = local.github_oidc_provider_arn
}

output "terraform_plan_role_arn" {
  description = "Set this as the TF_PLAN_ROLE_ARN_<ENV> GitHub repository variable."
  value       = aws_iam_role.terraform_plan.arn
}

output "terraform_deploy_role_arn" {
  description = "Set this as the TF_DEPLOY_ROLE_ARN_<ENV> GitHub repository variable and as deployment_role_arn in the environment tfvars file."
  value       = aws_iam_role.terraform_deploy.arn
}
